"""Pure deterministic orchestration rules: stale tracking, next steps, child context.

No LLM calls here: every rule is inspectable, repeatable and unit-testable.
"""

import json
from typing import Any

from .schemas import AttachedRun, Suggestion

# When a newer succeeded run of `trigger` arrives, earlier runs of these stages go stale.
INVALIDATES: dict[str, tuple[str, ...]] = {
    "rulebook": ("scrutiny", "plan", "fix"),
    "research": ("scrutiny",),
    "repository": ("plan",),
}

MAX_CONTEXT_ITEMS = 12


def _load_record(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row or not row.get("record"):
        return None
    raw = row["record"]
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def evaluate_runs(attached: list[AttachedRun],
                  run_rows: dict[str, dict[str, Any]]) -> list[AttachedRun]:
    """Attach live status from RunStore and compute stale/superseded flags chronologically.

    A failed child run never invalidates earlier succeeded results.
    """
    enriched: list[AttachedRun] = []
    for item in attached:
        row = run_rows.get(item.run_id) or {}
        enriched.append(item.model_copy(update={
            "status": str(row.get("status") or "missing"),
            "summary": row.get("summary"),
            "error": row.get("error"),
        }))

    # Track the latest succeeded seq for each stage.
    latest_ok_seq: dict[str, int] = {}
    latest_ok_id: dict[str, str] = {}
    for item in enriched:
        if item.status == "succeeded":
            latest_ok_seq[item.stage] = item.seq
            latest_ok_id[item.stage] = item.run_id

    result: list[AttachedRun] = []
    for item in enriched:
        stale = False
        reason: str | None = None
        superseded = item.status == "succeeded" and latest_ok_seq.get(item.stage, -1) > item.seq
        if item.status == "succeeded" and not superseded:
            for trigger, targets in INVALIDATES.items():
                if item.stage in targets and latest_ok_seq.get(trigger, -1) > item.seq:
                    stale = True
                    reason = f"new {trigger} run {latest_ok_id[trigger]}"
                    break
        result.append(item.model_copy(update={
            "stale": stale,
            "stale_reason": reason,
            "superseded": superseded,
        }))
    return result


def latest_by_stage(runs: list[AttachedRun]) -> dict[str, AttachedRun]:
    """Latest run per stage (succeeded or not, so failures remain visible)."""
    latest: dict[str, AttachedRun] = {}
    for item in runs:
        latest[item.stage] = item
    return latest


def latest_succeeded_by_stage(runs: list[AttachedRun]) -> dict[str, AttachedRun]:
    latest: dict[str, AttachedRun] = {}
    for item in runs:
        if item.status == "succeeded":
            latest[item.stage] = item
    return latest


def _scrutiny_blockers(record: dict[str, Any] | None) -> list[str]:
    if not record:
        return []
    reasons: list[str] = []
    for f in record.get("findings") or []:
        if f.get("severity") == "blocker":
            reasons.append(f"blocker finding: {f.get('title') or f.get('id')}")
    report = record.get("report") or {}
    verdict = report.get("verdict")
    if verdict in ("reduce_scope", "pivot", "reject"):
        reasons.append(f"verdict is {verdict}")
    resolved = {
        r.get("challenge_id")
        for r in (record.get("resolutions") or [])
        if r.get("resolved")
    }
    for c in record.get("challenges") or []:
        if c.get("blocking") and c.get("id") not in resolved:
            reasons.append(f"open blocking challenge {c.get('id')}")
    for u in report.get("unresolved") or []:
        reasons.append(f"unresolved: {u}")
    return reasons


def _rulebook_breaks(record: dict[str, Any] | None) -> list[str]:
    if not record:
        return []
    return [
        f"rule {c.get('id')} marked breaks"
        for c in (record.get("rule_checks") or [])
        if c.get("status") == "breaks"
    ]


def suggest_next_steps(runs: list[AttachedRun],
                       run_rows: dict[str, dict[str, Any]]) -> list[Suggestion]:
    """Deterministic next-step suggestions. The user always chooses what to run next."""
    if not runs:
        return [Suggestion(
            stage="rulebook",
            reason="Start by checking rules, deadlines and judging criteria.",
        )]

    ok = latest_succeeded_by_stage(runs)
    latest = latest_by_stage(runs)
    suggestions: list[Suggestion] = []
    seen: set[tuple[str, str]] = set()

    def add(stage: str, reason: str, based_on: list[str] | None = None) -> None:
        key = (stage, reason)
        if key not in seen:
            seen.add(key)
            suggestions.append(Suggestion(
                stage=stage,
                reason=reason,
                based_on_run_ids=list(dict.fromkeys(based_on or [])),
            ))

    # 1. Stale downstream results come first so nothing relies on outdated inputs.
    for stage in ("scrutiny", "plan", "fix"):
        item = ok.get(stage)
        if item and item.stale and item.stale_reason:
            add(stage, f"Previous {stage} run {item.run_id} is stale ({item.stale_reason}); "
                       f"re-run it.", [item.run_id])

    # 2. Failed fix suggests repository investigation or redesign/replanning.
    fix_item = latest.get("fix")
    if fix_item:
        fix_rec = _load_record(run_rows.get(fix_item.run_id))
        fix_failed = fix_item.status == "failed" or (
            fix_item.status == "succeeded" and fix_rec is not None and fix_rec.get("passed") is False
        )
        if fix_failed:
            add("repository",
                f"Fix run {fix_item.run_id} did not pass; investigate the repository code.",
                [fix_item.run_id])
            add("plan",
                f"Fix run {fix_item.run_id} did not pass; reconsider the design or tasks.",
                [fix_item.run_id])

    # 3. Scrutiny blockers suggest targeted research or redesign before planning.
    scrutiny_item = ok.get("scrutiny")
    blockers: list[str] = []
    if scrutiny_item and not scrutiny_item.stale:
        blockers = _scrutiny_blockers(_load_record(run_rows.get(scrutiny_item.run_id)))
        if blockers:
            add("research",
                f"Scrutiny flagged {blockers[0]}; research evidence or prior art.",
                [scrutiny_item.run_id])
            add("scrutiny",
                f"Scrutiny flagged {blockers[0]}; refine or redesign the proposal and re-evaluate.",
                [scrutiny_item.run_id])

    # 4. Rulebook violation suggests revising the idea and scrutinizing again.
    rulebook_item = ok.get("rulebook")
    if rulebook_item:
        breaks = _rulebook_breaks(_load_record(run_rows.get(rulebook_item.run_id)))
        if breaks:
            add("scrutiny",
                f"Rulebook check found {breaks[0]}; revise the idea and scrutinize it.",
                [rulebook_item.run_id])

    # 5. Repository findings after or without a plan suggest planning / replanning.
    repo_item = ok.get("repository")
    if repo_item:
        repo_rec = _load_record(run_rows.get(repo_item.run_id)) or {}
        if repo_rec.get("findings"):
            plan_item = ok.get("plan")
            if plan_item is None or plan_item.stale:
                based = [repo_item.run_id] + ([plan_item.run_id] if plan_item else [])
                add("plan",
                    f"Repository run {repo_item.run_id} found relevant code; update the plan.",
                    based)

    # 6. Early workflow progression when nothing is blocked or stale.
    if "rulebook" not in ok and "research" not in ok:
        add("research", "Gather cited web and paper evidence before finalizing the idea.")
    elif "rulebook" in ok and "research" not in ok:
        add("research", "Check prior art and technical claims to back up the idea.",
            [ok["rulebook"].run_id])
    elif "scrutiny" not in ok and ("rulebook" in ok or "research" in ok):
        deps = [ok[s].run_id for s in ("rulebook", "research") if s in ok]
        add("scrutiny", "Critically evaluate the idea using the gathered runs.", deps)
    elif scrutiny_item and not scrutiny_item.stale and not blockers and "plan" not in ok:
        add("plan", "No blockers remain in scrutiny; break the design into ordered tasks.",
            [scrutiny_item.run_id])

    return suggestions


def child_context(stage: str, runs: list[AttachedRun],
                  run_rows: dict[str, dict[str, Any]]) -> tuple[str, list[str]]:
    """Build upstream context citing exact run IDs for a child workflow.

    Only usable/verified items are included; rejected research claims are excluded.
    """
    ok = latest_succeeded_by_stage(runs)
    parts: list[str] = []
    used_ids: list[str] = []

    if stage == "scrutiny":
        rb = ok.get("rulebook")
        if rb:
            rec = _load_record(run_rows.get(rb.run_id)) or {}
            lines = [f"[run={rb.run_id}] Verified rulebook items:"]
            for r in (rec.get("rules") or [])[:MAX_CONTEXT_ITEMS]:
                if r.get("verified"):
                    lines.append(f"- {r.get('id')}: {r.get('text')}")
            for c in (rec.get("criteria") or [])[:MAX_CONTEXT_ITEMS]:
                if c.get("verified"):
                    pts = c.get("points")
                    pts_txt = f" ({pts:g} pts)" if isinstance(pts, (int, float)) else ""
                    lines.append(f"- {c.get('id')}{pts_txt}: {c.get('name')}")
            for d in (rec.get("deadlines") or [])[:MAX_CONTEXT_ITEMS]:
                if d.get("verified"):
                    lines.append(f"- {d.get('id')}: {d.get('what')} — {d.get('when')}")
            if len(lines) > 1:
                parts.append("\n".join(lines))
                used_ids.append(rb.run_id)

        rs = ok.get("research")
        if rs:
            rec = _load_record(run_rows.get(rs.run_id)) or {}
            lines = [f"[run={rs.run_id}] Usable research claims:"]
            for c in (rec.get("claims") or [])[:MAX_CONTEXT_ITEMS]:
                if c.get("quote_verified") and c.get("support") in ("supported", "partly"):
                    lines.append(
                        f"- {c.get('id')} [{c.get('source_id')}] ({c.get('support')}): "
                        f"{c.get('text')}"
                    )
            if len(lines) > 1:
                parts.append("\n".join(lines))
                used_ids.append(rs.run_id)

    elif stage == "research":
        sc = ok.get("scrutiny")
        if sc:
            rec = _load_record(run_rows.get(sc.run_id)) or {}
            blockers = _scrutiny_blockers(rec)
            if blockers:
                lines = [f"[run={sc.run_id}] Open scrutiny concerns:"]
                lines.extend(f"- {b}" for b in blockers[:MAX_CONTEXT_ITEMS])
                parts.append("\n".join(lines))
                used_ids.append(sc.run_id)

    elif stage == "plan":
        for src_stage in ("scrutiny", "repository", "rulebook"):
            item = ok.get(src_stage)
            if item and item.summary:
                parts.append(f"[run={item.run_id}] {src_stage}: {item.summary}")
                used_ids.append(item.run_id)

    return "\n\n".join(parts), used_ids
