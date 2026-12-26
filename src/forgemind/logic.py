"""Pure functions: no LLM, no I/O. Everything here is easy to unit test."""

import math
import re

from .schemas import (
    ROLES,
    CapacityClaim,
    Challenge,
    CritiqueDraft,
    Evidence,
    Finding,
    FindingDraft,
    Response,
    Review,
    TeamContext,
)

MAX_REVISION_ROUNDS = 2


def capacity_hours(team: TeamContext) -> float:
    return team.members * team.productive_hours_per_person


def check_capacity(claim: CapacityClaim) -> str:
    """Assumes each worker does one whole job at a time (no batching)."""
    most = claim.workers * int(claim.window_minutes // claim.minutes_per_job)
    needed = math.ceil(claim.demand / claim.workers) * claim.minutes_per_job
    verdict = "FITS" if claim.demand <= most else "DOES NOT FIT"
    return (
        f"{claim.what}: {claim.workers} workers, {claim.minutes_per_job:g} min per job, "
        f"{claim.window_minutes:g} min window -> at most {most} jobs. "
        f"Demand {claim.demand} needs {needed:g} min: {verdict}."
    )


MIN_QUOTE_CHARS = 6  # shorter "quotes" match almost any text, so prove nothing


def quote_found(quote: str, source: str, min_chars: int = MIN_QUOTE_CHARS) -> bool:
    """True if the quote really occurs in the source (ignoring case and spacing)."""
    norm = lambda s: " ".join(s.split()).casefold()
    needle = norm(quote)
    return len(needle) >= min_chars and needle in norm(source)


_UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
          "fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_WORDS = {w: i for i, w in enumerate(_UNITS)} | {w: 10 * i for i, w in enumerate(_TENS, 2)}


def numbers_in(text: str) -> set[float]:
    """Numbers written as digits (1,200 or 7.5) or as simple English words."""
    found = {float(n.replace(",", "")) for n in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)}
    found |= {float(_WORDS[w]) for w in re.findall(r"[a-z]+", text.casefold()) if w in _WORDS}
    return found


def unsupported_inputs(claim: CapacityClaim, source: str) -> list[str]:
    """Inputs whose value never appears in the source. The model may have made them up."""
    present = numbers_in(source)
    inputs = ("workers", "minutes_per_job", "window_minutes", "demand")
    return [f"{n}={getattr(claim, n):g}" for n in inputs if float(getattr(claim, n)) not in present]


def make_finding(draft: FindingDraft, finding_id: str, source: str) -> Finding:
    evidence = []
    if draft.quote:
        found = quote_found(draft.quote, source)
        evidence.append(Evidence(kind="proposal_quote", detail=draft.quote, verified=found))
    return Finding(**draft.model_dump(), id=finding_id, evidence=evidence)


def capacity_evidence(claim: CapacityClaim, source: str) -> Evidence:
    """Correct arithmetic on invented inputs is not a verified result."""
    detail = check_capacity(claim)
    missing = unsupported_inputs(claim, source)
    if missing:
        detail += f" WARNING: not stated in the material: {', '.join(missing)}."
    return Evidence(kind="computation", detail=detail, verified=not missing)


def computed_evidence(claims: list[CapacityClaim], source: str) -> list[Evidence]:
    return [capacity_evidence(c, source) for c in claims]


def latest_reviews(reviews: list[Review]) -> dict[str, Review]:
    latest: dict[str, Review] = {}
    for review in reviews:
        if review.role not in latest or review.round > latest[review.role].round:
            latest[review.role] = review
    return {role: latest[role] for role in ROLES if role in latest}


def changed_finding_ids(reviews: list[Review], since: int) -> set[str]:
    """IDs that are new or different in reviews added after position `since`."""
    changed: set[str] = set()
    for newest in reviews[since:]:
        earlier = [r for r in reviews[:since] if r.role == newest.role]
        before = {f.id: f for f in earlier[-1].findings} if earlier else {}
        changed |= {f.id for f in newest.findings if before.get(f.id) != f}
    return changed


def all_challenges(critiques) -> list[Challenge]:
    return [c for critique in critiques for c in critique.new_challenges]


def open_blocking(critiques) -> list[Challenge]:
    resolved = {r.challenge_id for cr in critiques for r in cr.resolutions if r.resolved}
    return [c for c in all_challenges(critiques) if c.blocking and c.id not in resolved]


def accept_challenges(draft: CritiqueDraft, reviews, critiques) -> list[Challenge]:
    """Drop challenges that point nowhere, then assign IDs."""
    latest = latest_reviews(reviews)
    changed = changed_finding_ids(reviews, critiques[-1].reviews_seen if critiques else 0)
    first_pass = not critiques
    start = len(all_challenges(critiques))
    accepted: list[Challenge] = []
    for c in draft.challenges:
        review = latest.get(c.target)
        if review is None or review.status == "failed":
            continue
        ids = {f.id for f in review.findings}
        if c.finding_id is not None and c.finding_id not in ids:
            continue
        # Later rounds may only attack what was just revised.
        if not first_pass and c.finding_id not in changed:
            continue
        accepted.append(Challenge(**c.model_dump(), id=f"c{start + len(accepted) + 1}"))
    return accepted


def should_revise(critiques) -> bool:
    """The stopping rules. True = run another revision round."""
    last = critiques[-1]
    if last.failed or not open_blocking(critiques):
        return False
    if len(critiques) - 1 >= MAX_REVISION_ROUNDS:
        return False
    if len(critiques) > 1 and not any(r.resolved for r in last.resolutions):
        return False  # stalled
    return True


def apply_responses(
    review: Review,
    challenges: list[Challenge],
    responses: list[Response],
    history: list[Review],
    source: str,
) -> Review:
    """Change only the findings that were actually challenged."""
    findings = {f.id: f for f in review.findings}
    mine = {c.id: c for c in challenges}
    numbers = [
        int(f.id.rsplit("-", 1)[1])
        for r in history
        if r.role == review.role
        for f in r.findings
    ]
    next_number = max(numbers, default=0) + 1
    for response in responses:
        challenge = mine.get(response.challenge_id)
        if challenge is None or response.action == "defend":
            continue
        target = challenge.finding_id
        if response.action == "withdraw":
            findings.pop(target, None)
        elif response.new_finding and target in findings:
            findings[target] = make_finding(response.new_finding, target, source)
        elif response.new_finding and target is None:
            new_id = f"{review.role}-{next_number:02d}"
            findings[new_id] = make_finding(response.new_finding, new_id, source)
            next_number += 1
    return Review(
        role=review.role,
        round=review.round + 1,
        status="ok",
        findings=list(findings.values()),
    )
