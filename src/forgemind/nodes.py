"""Graph nodes. Each takes state and returns only the keys it changes.

The model is passed in, so tests can use a fake one.
"""

import json
import logging
import time

import httpx

from langchain_core.exceptions import ModelError
from pydantic import ValidationError

from . import logic, prompts
from .schemas import (
    BaselineDraft,
    Critique,
    CritiqueDraft,
    ProblemDefinition,
    Report,
    Review,
    ReviewDraft,
    RevisionDraft,
    SynthesisDraft,
)

log = logging.getLogger("forgemind")


class QuotaExhausted(RuntimeError):
    """The daily limit is used up. Nothing later in the run can succeed."""


RETRY_WAITS = (10, 30)  # seconds; long enough for a per-minute limit to clear


def ask(model, schema, system: str, user: str):
    """One structured model call.

    Temporary errors get 3 tries, then the next backup model. Errors that cannot succeed
    on retry (bad key, bad request, unknown model) are raised at once. A daily quota
    error is never retried.
    """
    chain = model.with_structured_output(schema)
    messages = [("system", system), ("human", user)]
    attempt = 0
    while True:
        try:
            result = chain.invoke(messages)
            if result is None:
                raise ValueError("model returned no parsable output")
            return result
        except Exception as exc:
            if "PerDay" in str(exc):
                raise QuotaExhausted("Daily quota used up for this model.") from exc
            known = isinstance(exc, ModelError)
            if known and not exc.is_retryable:
                raise
            # Missing API keys / bad constructor config are permanent: fail immediately.
            if isinstance(exc, ValidationError) and "api key" in str(exc).lower():
                raise
            switchable = (
                known
                or isinstance(exc, (TimeoutError, ConnectionError, httpx.TransportError))
                or str(exc) == "model returned no parsable output"
            )
            if attempt < len(RETRY_WAITS):
                time.sleep(RETRY_WAITS[attempt])
                attempt += 1
            elif switchable and hasattr(model, "skip") and model.skip(exc):
                attempt = 0
            else:
                raise


def material(state) -> str:
    team = state["team"]
    problem = state.get("problem")
    source = f"{state['proposal']}\n{state.get('context') or ''}"
    claims = problem.capacity_claims if problem else []
    checks = [e.detail for e in logic.computed_evidence(claims, source)]
    computed = ""
    if checks:
        computed = (
            "\nCapacity figures computed by code. Use these numbers; dispute them only "
            "if an input or the no-batching assumption is wrong, or a WARNING is shown:\n" + "\n".join(checks)
        )
    return (
        f"<proposal>\n{state['proposal']}\n</proposal>\n"
        f"<context>\n{state.get('context') or 'none given'}\n</context>\n"
        f"Team: {team.members} people x {team.productive_hours_per_person} productive "
        f"hours = {logic.capacity_hours(team):g} person-hours (computed). "
        f"Skills: {', '.join(team.skills) or 'not stated'}."
        f"{computed}"
    )


def dump(items) -> str:
    return json.dumps([i.model_dump() for i in items], indent=1, ensure_ascii=False)


def make_intake(model):
    def intake(state):
        log.info("intake")
        problem = ask(model, ProblemDefinition, prompts.INTAKE, material(state))
        return {"problem": problem}

    return intake


def make_reviewer(model, role):
    def reviewer(state):
        log.info("review: %s", role)
        user = f"{material(state)}\nProblem definition:\n{state['problem'].model_dump_json()}"
        system = f"{prompts.COMMON}\n\n{prompts.ROLE_PROMPTS[role]}"
        # Catch errors here: one raising branch would discard the whole parallel step.
        try:
            draft = ask(model, ReviewDraft, system, user)
            findings = [
                logic.make_finding(f, f"{role}-{i:02d}", state["proposal"])
                for i, f in enumerate(draft.findings, 1)
            ]
            review = Review(role=role, round=0, status="ok", findings=findings)
        except QuotaExhausted:
            raise
        except Exception as exc:
            log.warning("review %s failed: %s", role, exc)
            review = Review(role=role, round=0, status="failed", error=str(exc))
        return {"reviews": [review]}

    return reviewer


def make_critic(model):
    def critic(state):
        log.info("critic")
        critiques = state["critiques"]
        open_ = logic.open_blocking(critiques)
        user = (
            f"{material(state)}\n\nLatest reviews:\n"
            f"{dump(logic.latest_reviews(state['reviews']).values())}\n\n"
            f"Open challenges:\n{dump(open_)}\n\n"
            f"Reviewer responses so far:\n{dump(state['responses'])}"
        )
        try:
            draft = ask(model, CritiqueDraft, prompts.CRITIC, user)
        except QuotaExhausted:
            raise
        except Exception as exc:
            log.warning("critic failed: %s", exc)
            return {"critiques": [Critique(failed=True)]}
        open_ids = {c.id for c in open_}
        return {
            "critiques": [
                Critique(
                    resolutions=[r for r in draft.resolutions if r.challenge_id in open_ids],
                    new_challenges=logic.accept_challenges(draft, state["reviews"], critiques),
                    reviews_seen=len(state["reviews"]),
                )
            ]
        }

    return critic


def make_revise(model):
    def revise(task):
        """Runs once per challenged reviewer. `task` comes from Send, not full state."""
        review, challenges = task["review"], task["challenges"]
        log.info("revise: %s", review.role)
        system = (
            f"{prompts.COMMON}\n\n{prompts.ROLE_PROMPTS[review.role]}\n\n{prompts.REVISE}"
        )
        user = (
            f"{material(task)}\n\nYour review:\n{review.model_dump_json()}\n\n"
            f"Challenges:\n{dump(challenges)}"
        )
        try:
            draft = ask(model, RevisionDraft, system, user)
        except QuotaExhausted:
            raise
        except Exception as exc:
            log.warning("revise %s failed: %s", review.role, exc)
            return {"responses": []}  # challenges stay open and get reported
        new_review = logic.apply_responses(
            review, challenges, draft.responses, task["history"], task["proposal"]
        )
        return {"reviews": [new_review], "responses": draft.responses}

    return revise


def make_synthesize(model):
    def synthesize(state):
        log.info("synthesis")
        latest = logic.latest_reviews(state["reviews"])
        failed = [r for r, review in latest.items() if review.status == "failed"]
        critiques = state["critiques"]
        unresolved = [
            f"{c.id} ({c.target} {c.finding_id or 'missing item'}): {c.question}"
            for c in logic.open_blocking(critiques)
        ]
        if not critiques:
            note = "Not adversarially reviewed: critic disabled."
        elif any(c.failed for c in critiques):
            note = "Adversarial review incomplete: a critic call failed."
        else:
            note = f"Adversarially reviewed, {len(critiques) - 1} revision round(s)."
        if len(failed) == len(latest):
            log.warning("all reviewers failed; no verdict")
            return {"report": None}
        user = (
            f"{material(state)}\n\nReviews:\n{dump(latest.values())}\n\n"
            f"Unresolved challenges:\n{json.dumps(unresolved)}\n"
            f"Reviewers that failed: {failed}"
        )
        try:
            draft = ask(model, SynthesisDraft, prompts.SYNTHESIS, user)
        except QuotaExhausted:
            raise
        except Exception as exc:
            log.warning("synthesis failed: %s", exc)
            return {"report": None}  # findings are still printed
        known = {f.id for r in latest.values() for f in r.findings}
        data = draft.model_dump()
        data["top_risks"] = [i for i in draft.top_risks if i in known]
        # These three are set by code so the model cannot smooth them away.
        report = Report(**data, unresolved=unresolved, failed_reviews=failed, review_note=note)
        return {"report": report}

    return synthesize


def baseline(model, state):
    """One prompt, no graph. The thing the multi-agent version has to beat."""
    draft = ask(model, BaselineDraft, f"{prompts.COMMON}\n\n{prompts.BASELINE}", material(state))
    findings = [
        logic.make_finding(f, f"baseline-{i:02d}", state["proposal"])
        for i, f in enumerate(draft.findings, 1)
    ]
    report = Report(
        verdict=draft.verdict,
        summary=draft.summary,
        top_risks=[f.id for f in findings[:3]],
        changes=draft.changes,
        review_note="Single-prompt baseline.",
    )
    return findings, report
