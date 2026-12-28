"""Deterministic normalization of upstream workflow outputs into PlanningContext.

Never treats missing, unassessed, or failed upstream runs as compliant.
Detects contradictory upstream signals explicitly.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .planning_schemas import (
    EvidenceRef,
    PlanningContext,
    ResearchClaimRef,
    RuleConstraint,
    ScopeItem,
    ScrutinyFindingRef,
    TeamMember,
    UpstreamConflict,
)

_PAID_RULE_RE = re.compile(
    r"\b(no|not|must not|prohibit\w*|forbid\w*|ban\w*)\b.{0,40}\b(paid|commercial|billing)\b"
    r"|\b(free[- ]tier only|no paid api|no paid cloud|open[- ]source only)\b",
    re.IGNORECASE,
)
_DELIVERABLE_RE = re.compile(
    r"\b(submit|submission|deliver\w*|demo|video|pitch|presentation|github|repo|repository|deploy\w*)\b",
    re.IGNORECASE,
)
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "will", "must",
    "have", "not", "all", "are", "was", "but", "can", "use", "using", "our", "your",
})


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


def _tokens(text: str) -> set[str]:
    return {
        w for w in re.findall(r"[a-z0-9]{3,}", text.casefold())
        if w not in _STOPWORDS
    }


def _detect_conflicts(
    rules: list[RuleConstraint],
    findings: list[ScrutinyFindingRef],
    verdict: str | None,
    paid_prohibited: bool,
    original_goal: str,
) -> list[UpstreamConflict]:
    conflicts: list[UpstreamConflict] = []
    idx = 1

    # 1. Scrutiny says proceed while blocker findings are open.
    blockers = [f for f in findings if f.severity == "blocker"]
    if verdict == "proceed" and blockers:
        conflicts.append(UpstreamConflict(
            id=f"CF{idx}",
            topic="scrutiny_verdict_vs_blockers",
            description=(
                f"Scrutiny verdict is 'proceed', but {len(blockers)} blocker finding(s) remain open: "
                + ", ".join(f.id for f in blockers[:5])
            ),
            source_a=f"scrutiny:verdict={verdict}",
            source_b=f"scrutiny:blockers={','.join(f.id for f in blockers[:5])}",
            severity="error",
        ))
        idx += 1

    # 2. Rule marked compliant by Rulebook, yet a Scrutiny blocker mentions the same rule ID or topic.
    for r in rules:
        if r.status != "compliant":
            continue
        r_pat = re.compile(rf"\b{re.escape(r.id)}\b", re.IGNORECASE)
        r_toks = _tokens(r.text)
        for f in blockers:
            f_text = f"{f.title} {f.claim} {f.action}"
            overlap = len(r_toks & _tokens(f_text))
            if r_pat.search(f_text) or overlap >= 4:
                conflicts.append(UpstreamConflict(
                    id=f"CF{idx}",
                    topic=f"rule_vs_scrutiny:{r.id}",
                    description=(
                        f"Rulebook marked {r.id} as compliant, but scrutiny blocker {f.id} "
                        f"({f.title}) flags a potential conflict."
                    ),
                    source_a=f"{r.run_id}:{r.id}=compliant",
                    source_b=f"{f.run_id}:{f.id}=blocker",
                    severity="warning",
                ))
                idx += 1
                break

    # 3. Rulebook prohibits paid services, yet goal explicitly mentions paid API/cloud.
    if paid_prohibited and re.search(r"\bpaid\b|\bgoogle maps api\b", original_goal, re.IGNORECASE):
        conflicts.append(UpstreamConflict(
            id=f"CF{idx}",
            topic="paid_service_conflict",
            description="Goal references a paid service/API while rulebook prohibits paid dependencies.",
            source_a="rulebook:paid_services_prohibited",
            source_b="goal:paid_reference",
            severity="error",
        ))
        idx += 1

    # 4. Contradictory scrutiny findings on the same rule/topic (one says proceed/minor vs blocker).
    # Keep deterministic: check duplicate blocker titles across roles as visibility info,
    # and explicit opposite claims ('allow' vs 'forbid'/'violation').
    allow_findings = [f for f in findings if re.search(r"\ballowed\b|\bcompliant\b|\bpermitted\b", f.claim, re.IGNORECASE)]
    for af in allow_findings:
        af_toks = _tokens(f"{af.title} {af.claim}")
        for bf in blockers:
            if bf.id == af.id:
                continue
            if len(af_toks & _tokens(f"{bf.title} {bf.claim}")) >= 3:
                conflicts.append(UpstreamConflict(
                    id=f"CF{idx}",
                    topic=f"scrutiny_internal:{af.id}_{bf.id}",
                    description=(
                        f"Scrutiny finding {af.id} suggests compliance/allowance while "
                        f"blocker {bf.id} ({bf.title}) flags a violation."
                    ),
                    source_a=f"{af.run_id}:{af.id}",
                    source_b=f"{bf.run_id}:{bf.id}",
                    severity="warning",
                ))
                idx += 1
                break

    return conflicts


def build_team_members(
    count: int | None,
    hours_per_person: float | None,
    explicit_members: list[TeamMember] | None = None,
) -> tuple[list[TeamMember], bool, float | None]:
    """Normalize team members and compute total person-hours deterministically."""
    if explicit_members:
        total = round(sum(m.available_hours for m in explicit_members), 2)
        return list(explicit_members), True, total
    if count is not None and count > 0 and hours_per_person is not None and hours_per_person > 0:
        members = [
            TeamMember(
                id=f"M{i}",
                name=f"Member {i}",
                available_hours=round(float(hours_per_person), 2),
                skills=[],
                skills_known=False,
            )
            for i in range(1, count + 1)
        ]
        return members, True, round(count * float(hours_per_person), 2)
    return [], False, None


def normalize_planning_context(
    *,
    project: str,
    goal: str,
    runs: list[Any] | None = None,
    run_rows: dict[str, dict[str, Any]] | None = None,
    members_count: int | None = None,
    hours_per_person: float | None = None,
    team_members: list[TeamMember] | None = None,
    elapsed_hours: float | None = None,
    reserve_hours: float | None = None,
    deadline: str = "",
    existing_decisions: list[str] | None = None,
    scope_items: list[ScopeItem] | None = None,
    raw_constraints_text: str = "",
    expected_stages: tuple[str, ...] = ("rulebook", "research", "scrutiny"),
) -> PlanningContext:
    """Build a normalized PlanningContext from session runs and profile metadata."""
    rows = run_rows or {}
    attached = list(runs or [])

    latest_ok: dict[str, Any] = {}
    failed_runs: list[str] = []
    for item in attached:
        status = getattr(item, "status", None) or (rows.get(item.run_id) or {}).get("status")
        if status == "succeeded":
            latest_ok[item.stage] = item
        elif status in ("failed", "interrupted"):
            failed_runs.append(f"{item.stage}:{item.run_id} ({status})")

    missing_stages = [s for s in expected_stages if s not in latest_ok]

    rules_out: list[RuleConstraint] = []
    deliverables: list[str] = []
    deadlines: list[str] = []
    research_claims: list[ResearchClaimRef] = []
    research_limitations: list[str] = []
    scrutiny_verdict: str | None = None
    scrutiny_summary = ""
    scrutiny_findings: list[ScrutinyFindingRef] = []
    required_changes: list[str] = []
    repository_refs: list[EvidenceRef] = []
    evidence_index: list[EvidenceRef] = []
    uncertainties: list[str] = []
    budget_restrictions: list[str] = []
    infra_restrictions: list[str] = []
    upstream_run_ids: list[str] = []
    paid_prohibited = False

    # --- Rulebook ---
    rb_item = latest_ok.get("rulebook")
    if rb_item is not None:
        upstream_run_ids.append(rb_item.run_id)
        rec = _load_record(rows.get(rb_item.run_id)) or {}
        checks_by_id = {
            str(rc.get("id")): rc
            for rc in (rec.get("rule_checks") or [])
            if isinstance(rc, dict) and rc.get("id")
        }
        for r in rec.get("rules") or []:
            if not isinstance(r, dict):
                continue
            rid = str(r.get("id") or "")
            text = str(r.get("text") or "").strip()
            verified = bool(r.get("verified"))
            disq = bool(r.get("disqualifying"))
            rc = checks_by_id.get(rid)
            if rc:
                raw_st = str(rc.get("status") or "").casefold()
                if raw_st == "breaks":
                    st = "violation"
                elif raw_st in ("at_risk", "risk"):
                    st = "at_risk"
                elif raw_st in ("ok", "compliant", "pass", "passes"):
                    st = "compliant"
                else:
                    st = "unassessed"
                note = str(rc.get("why") or "").strip()
            else:
                st = "unassessed"
                note = "Not yet assessed against the current idea"
            rules_out.append(RuleConstraint(
                id=rid,
                text=text,
                disqualifying=disq,
                verified=verified,
                status=st,
                assessment_note=note,
                run_id=rb_item.run_id,
                quote=str(r.get("quote") or ""),
            ))
            kind_map = {
                "compliant": "compliant_rule",
                "violation": "rule_violation",
                "at_risk": "unresolved_uncertainty",
                "unassessed": "unassessed_rule",
            }
            evidence_index.append(EvidenceRef(
                ref_id=rid,
                run_id=rb_item.run_id,
                workflow="rulebook",
                kind=kind_map.get(st, "extracted_rule") if verified else "unassessed_rule",
                summary=text,
                verified=verified,
                confidence="high" if verified else "low",
            ))
            if verified and _PAID_RULE_RE.search(text):
                paid_prohibited = True
                budget_restrictions.append(f"{rid}: {text}")
            if verified and _DELIVERABLE_RE.search(text):
                deliverables.append(f"{rid}: {text}")
            if st == "unassessed":
                uncertainties.append(f"Rule {rid} is unassessed against the current idea.")
        for d in rec.get("deadlines") or []:
            if isinstance(d, dict) and d.get("verified"):
                what = str(d.get("what") or "").strip()
                when = str(d.get("when") or "").strip()
                deadlines.append(f"{d.get('id')}: {what} — {when}")
                if _DELIVERABLE_RE.search(what):
                    deliverables.append(f"{d.get('id')}: {what} ({when})")
        for u in rec.get("unclear") or []:
            uncertainties.append(f"Rulebook unclear item: {u}")
        for m in rec.get("missed") or []:
            uncertainties.append(f"Rulebook line needs manual review: {m}")

    # --- Research ---
    rs_item = latest_ok.get("research")
    if rs_item is not None:
        upstream_run_ids.append(rs_item.run_id)
        rec = _load_record(rows.get(rs_item.run_id)) or {}
        sources = {
            str(s.get("id")): s
            for s in (rec.get("sources") or [])
            if isinstance(s, dict) and s.get("id")
        }
        seen_texts: set[str] = set()
        for c in rec.get("claims") or []:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or "")
            text = str(c.get("text") or "").strip()
            norm = re.sub(r"\s+", " ", text.casefold())
            if norm in seen_texts and norm:
                research_limitations.append(f"Duplicate research claim {cid} deduplicated.")
                continue
            seen_texts.add(norm)
            q_ok = bool(c.get("quote_verified"))
            support = str(c.get("support") or "unchecked")
            is_supported = q_ok and support == "supported"
            kind = "supported_claim" if is_supported else "weak_evidence"
            sid = str(c.get("source_id") or "")
            url = str((sources.get(sid) or {}).get("url") or "")
            lim = ""
            if not q_ok:
                lim = "Quote not verified in source text."
            elif support != "supported":
                lim = f"Support assessed as '{support}'."
            research_claims.append(ResearchClaimRef(
                id=cid,
                text=text,
                source_id=sid,
                source_url=url,
                support=support,
                quote_verified=q_ok,
                kind=kind,
                limitations=lim,
                run_id=rs_item.run_id,
            ))
            evidence_index.append(EvidenceRef(
                ref_id=cid,
                run_id=rs_item.run_id,
                workflow="research",
                kind=kind,
                summary=text,
                verified=q_ok,
                confidence="high" if is_supported else "low",
            ))

    # --- Scrutiny ---
    sc_item = latest_ok.get("scrutiny")
    if sc_item is not None:
        upstream_run_ids.append(sc_item.run_id)
        rec = _load_record(rows.get(sc_item.run_id)) or {}
        report = rec.get("report") or {}
        if isinstance(report, dict):
            raw_verdict = report.get("verdict")
            scrutiny_verdict = str(raw_verdict) if raw_verdict else None
            scrutiny_summary = str(report.get("summary") or "").strip()
            required_changes = [str(ch).strip() for ch in (report.get("changes") or []) if str(ch).strip()]
            for u in report.get("unresolved") or []:
                uncertainties.append(f"Scrutiny unresolved: {u}")
        for f in rec.get("findings") or []:
            if not isinstance(f, dict):
                continue
            fid = str(f.get("id") or "")
            sev = str(f.get("severity") or "major")
            if sev not in ("blocker", "major", "minor"):
                sev = "major"
            evs = f.get("evidence") or []
            verified = any(isinstance(e, dict) and e.get("verified") for e in evs)
            ref = ScrutinyFindingRef(
                id=fid,
                severity=sev,  # type: ignore[arg-type]
                title=str(f.get("title") or fid or "Finding").strip(),
                claim=str(f.get("claim") or "").strip(),
                action=str(f.get("action") or "").strip(),
                basis=str(f.get("basis") or "inference"),
                verified=verified,
                run_id=sc_item.run_id,
            )
            scrutiny_findings.append(ref)
            evidence_index.append(EvidenceRef(
                ref_id=fid,
                run_id=sc_item.run_id,
                workflow="scrutiny",
                kind="scrutiny_finding",
                summary=f"[{sev}] {ref.title}",
                verified=verified,
                confidence="high" if verified else ("medium" if ref.basis == "from_input" else "low"),
            ))
        # Sort blockers first so downstream views never hide blockers.
        scrutiny_findings.sort(
            key=lambda f: {"blocker": 0, "major": 1, "minor": 2}.get(f.severity, 3)
        )
        # Preserve scrutiny team context when caller didn't supply team info.
        sc_team = rec.get("team") or {}
        if (members_count is None and not team_members
                and isinstance(sc_team, dict) and sc_team.get("members")):
            members_count = int(sc_team["members"])
            if hours_per_person is None and sc_team.get("productive_hours_per_person"):
                hours_per_person = float(sc_team["productive_hours_per_person"])

    # --- Repository ---
    rp_item = latest_ok.get("repository")
    if rp_item is not None:
        upstream_run_ids.append(rp_item.run_id)
        rec = _load_record(rows.get(rp_item.run_id)) or {}
        for f in rec.get("findings") or []:
            if not isinstance(f, dict) or not f.get("verified"):
                continue
            path = str(f.get("path") or "")
            line = f.get("line")
            loc = f"{path}:{line}" if line is not None else path
            ev = EvidenceRef(
                ref_id=f"repo:{loc}",
                run_id=rp_item.run_id,
                workflow="repository",
                kind="repository_citation",
                summary=str(f.get("explanation") or ""),
                verified=True,
                confidence="high" if f.get("review") == "holds" else "medium",
            )
            repository_refs.append(ev)
            evidence_index.append(ev)

    members, team_known, total_ph = build_team_members(members_count, hours_per_person, team_members)
    if not team_known:
        uncertainties.append("Team member count or individual available hours are unknown.")
    elif any(not m.skills_known for m in members):
        uncertainties.append("Team member skill profiles are not specified.")

    if failed_runs:
        uncertainties.append("Failed upstream run(s) were NOT treated as compliant: " + ", ".join(failed_runs))
    if missing_stages:
        uncertainties.append("Missing upstream stage(s): " + ", ".join(missing_stages))

    # Auto-infer paid prohibition from raw constraints text as well.
    if not paid_prohibited and raw_constraints_text and _PAID_RULE_RE.search(raw_constraints_text):
        paid_prohibited = True
        budget_restrictions.append("Paid APIs/services prohibited by supplied constraints.")

    # Avoid double-counting reserve when explicitly provided; otherwise keep None until configured.
    eff_deadline = deadline.strip()
    if not eff_deadline and deadlines:
        eff_deadline = deadlines[0]

    conflicts = _detect_conflicts(rules_out, scrutiny_findings, scrutiny_verdict, paid_prohibited, goal)

    # Deduplicate deliverables while preserving order.
    seen_deliv: list[str] = list(dict.fromkeys(deliverables))

    return PlanningContext(
        project=project,
        original_goal=goal.strip(),
        mvp_scope=goal.strip(),
        scope_items=list(scope_items or []),
        rules=rules_out,
        mandatory_deliverables=seen_deliv,
        deadlines=deadlines,
        research_claims=research_claims,
        research_limitations=research_limitations,
        scrutiny_verdict=scrutiny_verdict,
        scrutiny_summary=scrutiny_summary,
        scrutiny_findings=scrutiny_findings,
        required_changes=required_changes,
        repository_refs=repository_refs,
        team_members=members,
        team_info_known=team_known,
        total_person_hours=total_ph,
        elapsed_hours=elapsed_hours,
        reserve_hours=reserve_hours,
        absolute_deadline=eff_deadline,
        budget_restrictions=budget_restrictions,
        paid_services_prohibited=paid_prohibited,
        infrastructure_restrictions=infra_restrictions,
        existing_decisions=list(existing_decisions or []),
        evidence_index=evidence_index,
        assumptions=[],
        uncertainties=uncertainties,
        conflicts=conflicts,
        failed_upstream_runs=failed_runs,
        missing_upstream_stages=missing_stages,
        upstream_run_ids=list(dict.fromkeys(upstream_run_ids)),
        raw_constraints_text=raw_constraints_text,
    )
