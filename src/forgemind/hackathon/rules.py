"""Pure deterministic orchestration rules: stale tracking, next steps, child context.

No LLM calls here: every rule is inspectable, repeatable and unit-testable.
"""

import json
from datetime import datetime
from typing import Any

from .schemas import AttachedRun, ScrutinyBlocker, Suggestion

# When a newer succeeded run of `trigger` arrives, earlier runs of these stages go stale.
INVALIDATES: dict[str, tuple[str, ...]] = {
    "rulebook": ("scrutiny", "plan", "fix"),
    "research": ("scrutiny", "plan"),
    "scrutiny": ("plan",),
    "repository": ("plan",),
}

# Upstream stages whose in-flight runs should finish before starting the target stage.
UPSTREAM_STAGES: dict[str, tuple[str, ...]] = {
    "scrutiny": ("rulebook", "research", "repository"),
    "research": ("rulebook", "scrutiny"),
    "plan": ("rulebook", "research", "scrutiny", "repository"),
    "repository": ("rulebook", "research", "scrutiny", "plan"),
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


def _parse_ts(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def in_flight_upstream(stage: str, runs: list[AttachedRun]) -> list[AttachedRun]:
    """Return attached upstream runs for `stage` that are still queued or running."""
    deps = set(UPSTREAM_STAGES.get(stage, ()))
    if not deps:
        return []
    return [r for r in runs if r.stage in deps and r.status in ("queued", "running")]


def evaluate_runs(attached: list[AttachedRun],
                  run_rows: dict[str, dict[str, Any]]) -> list[AttachedRun]:
    """Attach live status from RunStore and compute stale/superseded flags chronologically.

    A failed child run never invalidates earlier succeeded results.
    Also marks a downstream run stale if an upstream run finished AFTER the downstream
    run started and was missing from its `input_run_ids` (catches concurrent-launch races).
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
            item_created = _parse_ts((run_rows.get(item.run_id) or {}).get("created_at"))
            for trigger, targets in INVALIDATES.items():
                if item.stage not in targets:
                    continue
                trig_seq = latest_ok_seq.get(trigger, -1)
                if trig_seq < 0:
                    continue
                trig_id = latest_ok_id[trigger]
                if trig_seq > item.seq:
                    stale = True
                    reason = f"new {trigger} run {trig_id}"
                    break
                trig_finished = _parse_ts((run_rows.get(trig_id) or {}).get("finished_at"))
                if (
                    item_created is not None
                    and trig_finished is not None
                    and trig_finished > item_created
                    and trig_id not in item.input_run_ids
                ):
                    stale = True
                    reason = f"{trigger} run {trig_id} finished after this run started"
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


def _rulebook_lines(run_id: str, rec: dict[str, Any], *, checks: bool = False) -> list[str]:
    lines = [f"[run={run_id}] Verified rulebook items:"]
    # Filter verified rules BEFORE limiting, and never drop disqualifying rules.
    verified_rules = [r for r in (rec.get("rules") or []) if r.get("verified")]
    verified_rules.sort(key=lambda r: 0 if r.get("disqualifying") else 1)
    other_count = 0
    omitted_rules = 0
    for r in verified_rules:
        if r.get("disqualifying"):
            lines.append(f"- {r.get('id')} [disqualifying]: {r.get('text')}")
        elif other_count < MAX_CONTEXT_ITEMS:
            lines.append(f"- {r.get('id')}: {r.get('text')}")
            other_count += 1
        else:
            omitted_rules += 1
    if omitted_rules:
        lines.append(f"- (... {omitted_rules} additional non-disqualifying rule(s) omitted)")
    verified_criteria = [c for c in (rec.get("criteria") or []) if c.get("verified")]
    for c in verified_criteria[:MAX_CONTEXT_ITEMS]:
        pts = c.get("points")
        pts_txt = f" ({pts:g} pts)" if isinstance(pts, (int, float)) else ""
        lines.append(f"- {c.get('id')}{pts_txt}: {c.get('name')}")
    verified_deadlines = [d for d in (rec.get("deadlines") or []) if d.get("verified")]
    for d in verified_deadlines[:MAX_CONTEXT_ITEMS]:
        lines.append(f"- {d.get('id')}: {d.get('what')} — {d.get('when')}")
    if checks:
        flagged = [
            rc for rc in (rec.get("rule_checks") or [])
            if rc.get("status") in ("breaks", "at_risk")
        ]
        flagged.sort(key=lambda rc: 0 if rc.get("status") == "breaks" else 1)
        for rc in flagged:
            why = f": {rc.get('why')}" if rc.get("why") else ""
            lines.append(f"- {rc.get('id')} ({rc.get('status')}){why}")
    return lines if len(lines) > 1 else []


def _research_lines(run_id: str, rec: dict[str, Any]) -> list[str]:
    lines = [f"[run={run_id}] Usable research claims:"]
    usable = [
        c for c in (rec.get("claims") or [])
        if c.get("quote_verified") and c.get("support") in ("supported", "partly")
    ]
    for c in usable[:MAX_CONTEXT_ITEMS]:
        lines.append(
            f"- {c.get('id')} [{c.get('source_id')}] ({c.get('support')}): "
            f"{c.get('text')}"
        )
    if len(usable) > MAX_CONTEXT_ITEMS:
        lines.append(f"- (... {len(usable) - MAX_CONTEXT_ITEMS} additional research claim(s) omitted)")
    return lines if len(lines) > 1 else []


def _scrutiny_lines(run_id: str, rec: dict[str, Any]) -> list[str]:
    lines = [f"[run={run_id}] Scrutiny findings and verdict:"]
    report = rec.get("report") or {}
    if report.get("verdict"):
        summary = f" — {report.get('summary')}" if report.get("summary") else ""
        lines.append(f"- Verdict: {report.get('verdict')}{summary}")
    for chk in (rec.get("checks") or []):
        if isinstance(chk, dict) and chk.get("detail"):
            vtag = "verified" if chk.get("verified") else "unchecked"
            lines.append(f"- Check [{vtag}]: {chk.get('detail')}")
    # Sort blocker BEFORE major, and NEVER drop blocker findings.
    findings = [
        f for f in (rec.get("findings") or [])
        if isinstance(f, dict) and f.get("severity") in ("blocker", "major")
    ]
    findings.sort(key=lambda f: 0 if f.get("severity") == "blocker" else 1)
    major_count = 0
    omitted_majors = 0
    for f in findings:
        sev = f.get("severity")
        if sev == "major":
            if major_count >= MAX_CONTEXT_ITEMS:
                omitted_majors += 1
                continue
            major_count += 1
        fid = f.get("id")
        title = f.get("title") or fid or "finding"
        label = f"{fid}: {title}" if fid and fid != title else str(title)
        claim = f.get("claim") or ""
        action = f.get("action") or ""
        detail = f": {claim}" if claim else ""
        fix_txt = f" (action: {action})" if action else ""
        lines.append(f"- [{sev}] {label}{detail}{fix_txt}")
    if omitted_majors:
        lines.append(f"- (... {omitted_majors} additional major finding(s) omitted)")
    for ch in _scrutiny_blockers(rec):
        if ch.startswith(("open blocking challenge", "unresolved:")):
            lines.append(f"- {ch}")
    top_risks = report.get("top_risks") or []
    if top_risks:
        lines.append(f"- Top risks: {', '.join(str(x) for x in top_risks)}")
    for change in (report.get("changes") or [])[:MAX_CONTEXT_ITEMS]:
        lines.append(f"- Required change: {change}")
    return lines if len(lines) > 1 else []


def _repository_lines(run_id: str, rec: dict[str, Any]) -> list[str]:
    commit = str(rec.get("commit") or "")[:10]
    head = f"[run={run_id}] Verified repository findings" + (f" (@ {commit}):" if commit else ":")
    lines = [head]
    verified = [f for f in (rec.get("findings") or []) if f.get("verified")]
    for f in verified[:MAX_CONTEXT_ITEMS]:
        path = f.get("path") or ""
        line = f.get("line")
        loc = f"{path}:{line}" if line else path
        review = f" [{f.get('review')}]" if f.get("review") else ""
        lines.append(f"- {loc}{review}: {f.get('explanation') or ''}")
    return lines if len(lines) > 1 else []


def _plan_lines(run_id: str, rec: dict[str, Any]) -> list[str]:
    lines = [f"[run={run_id}] Current plan design:"]
    design = rec.get("design") or {}
    if isinstance(design, dict):
        if design.get("summary"):
            lines.append(f"- Summary: {design.get('summary')}")
        for comp in (design.get("components") or [])[:MAX_CONTEXT_ITEMS]:
            if isinstance(comp, dict) and comp.get("name"):
                resp = f": {comp.get('responsibility')}" if comp.get("responsibility") else ""
                lines.append(f"- Component {comp.get('name')}{resp}")
    for w in (rec.get("warnings") or [])[:5]:
        lines.append(f"- Warning: {w}")
    return lines if len(lines) > 1 else []


def child_context(stage: str, runs: list[AttachedRun],
                  run_rows: dict[str, dict[str, Any]]) -> tuple[str, list[str]]:
    """Build structured upstream context citing exact run IDs for a child workflow.

    Only verified/usable items are included; rejected research claims and unverified
    citations are excluded.
    """
    ok = latest_succeeded_by_stage(runs)
    parts: list[str] = []
    used_ids: list[str] = []

    def add_section(src_stage: str, builder) -> None:
        item = ok.get(src_stage)
        if not item:
            return
        rec = _load_record(run_rows.get(item.run_id)) or {}
        lines = builder(item.run_id, rec)
        if lines:
            parts.append("\n".join(lines))
            used_ids.append(item.run_id)

    if stage == "scrutiny":
        add_section("rulebook", _rulebook_lines)
        add_section("research", _research_lines)
        add_section("repository", _repository_lines)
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
        add_section("rulebook", _rulebook_lines)
    elif stage == "plan":
        add_section("rulebook", lambda rid, rec: _rulebook_lines(rid, rec, checks=True))
        add_section("research", _research_lines)
        add_section("scrutiny", _scrutiny_lines)
        add_section("repository", _repository_lines)
    elif stage == "repository":
        add_section("scrutiny", _scrutiny_lines)
        add_section("plan", _plan_lines)
        add_section("rulebook", lambda rid, rec: _rulebook_lines(rid, rec, checks=True))
        add_section("research", _research_lines)
    return "\n\n".join(parts), used_ids


def required_plan_constraints(
    runs: list[AttachedRun],
    run_rows: dict[str, dict[str, Any]],
) -> list[str]:
    """Return mandatory rulebook breaks and fresh scrutiny blockers for plan validation."""
    ok = latest_succeeded_by_stage(runs)
    required: list[str] = []
    rb = ok.get("rulebook")
    if rb and not rb.stale:
        rb_rec = _load_record(run_rows.get(rb.run_id)) or {}
        for rc in rb_rec.get("rule_checks") or []:
            if rc.get("status") == "breaks":
                required.append(f"rule {rc.get('id')} (breaks): {rc.get('why') or ''}".strip())
    sc = ok.get("scrutiny")
    if sc and not sc.stale:
        sc_rec = _load_record(run_rows.get(sc.run_id)) or {}
        for f in sc_rec.get("findings") or []:
            if isinstance(f, dict) and f.get("severity") == "blocker":
                fid = f.get("id") or "blocker"
                title = f.get("title") or fid
                required.append(f"{fid} (blocker): {title}")
    return required


def scrutiny_blocker_items(
    runs: list[AttachedRun],
    run_rows: dict[str, dict[str, Any]],
) -> list[ScrutinyBlocker]:
    """Extract blocker and major findings from the latest fresh scrutiny run."""
    sc = latest_succeeded_by_stage(runs).get("scrutiny")
    if sc is None or sc.stale:
        return []
    rec = _load_record(run_rows.get(sc.run_id)) or {}
    raw_findings = [
        f for f in (rec.get("findings") or [])
        if isinstance(f, dict) and f.get("severity") in ("blocker", "major")
    ]
    raw_findings.sort(key=lambda f: 0 if f.get("severity") == "blocker" else 1)
    items: list[ScrutinyBlocker] = []
    for f in raw_findings[:MAX_CONTEXT_ITEMS]:
        title = str(f.get("title") or f.get("id") or "Finding").strip()
        items.append(ScrutinyBlocker(
            run_id=sc.run_id,
            title=title,
            severity=str(f.get("severity")),
            claim=str(f.get("claim") or "").strip(),
            action=str(f.get("action") or "").strip(),
        ))
    return items
