"""Deterministic backend constraint & quality validation for Planning.

Zero LLM calls. Produces structured ValidationReport, PlanMetrics, targeted
revision feedback, and version diffs.
"""

from __future__ import annotations

import re
from typing import Any

from .planning_schemas import (
    DesignDraft,
    PlanMetrics,
    PlanningContext,
    PlanStatus,
    PlanVersionDiff,
    ScheduleResult,
    TaskDraft,
    ValidationIssue,
    ValidationReport,
)

_PAID_VENDOR_RE = re.compile(
    r"\b(google maps api|mapbox paid|aws (?:rds|ec2|sagemaker|bedrock|eks|lambda)|"
    r"azure openai|gcp vertex|paid api|paid cloud|twilio|sendgrid paid|"
    r"openai api|anthropic api|stripe billing)\b",
    re.IGNORECASE,
)
_VAGUE_TITLE_RE = re.compile(
    r"^(complete|finish|build|do|make|implement|setup|set up)\s+"
    r"(backend|frontend|app|system|project|everything|ui|api|ml|ai|service|database)\.?$",
    re.IGNORECASE,
)
_TEST_TASK_RE = re.compile(r"\b(test|tests|testing|pytest|unit test|integration test|verify|qa)\b", re.IGNORECASE)
_DEPLOY_TASK_RE = re.compile(r"\b(deploy|deployment|host|hosting|release|publish|docker|ci/cd|render|railway|vercel|fly\.io)\b", re.IGNORECASE)
_DEMO_TASK_RE = re.compile(r"\b(demo|video|pitch|presentation|submission|submit|readme|github submission)\b", re.IGNORECASE)
_SECURITY_TEST_RE = re.compile(r"\b(security|token|expir\w*|rate limit|duplicate|privacy|auth|pii|sanitiz\w*)\b", re.IGNORECASE)
_FALSE_STORAGE_RE = re.compile(
    r"\b(temporary|temp|in[- ]memory|ephemeral)\s+(storage|cache|store|data).{0,30}\b(not storage|no storage|zero storage)\b"
    r"|\b(anonymous|no name).{0,35}\b(automatically private|no privacy risk|cannot be tracked|not personal)\b",
    re.IGNORECASE,
)
_ZERO_EXPIRED_RE = re.compile(
    r"\b(expired|stale|missing)\b.{0,40}\b(default\w*|treat\w*|reset\w*|show\w*|return\w*|set\w*)\b.{0,20}\b(0|zero|empty)\b",
    re.IGNORECASE,
)
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "will", "must",
    "have", "not", "all", "are", "was", "but", "can", "use", "using", "our", "your",
    "app", "api", "service", "system", "build", "create", "implement", "add",
})


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().casefold())


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", text.casefold()) if w not in _STOPWORDS}


def _has_deliverable(tasks: list[TaskDraft], category: str, pattern: re.Pattern[str]) -> bool:
    return any(
        t.category == category or pattern.search(f"{t.title} {t.description}")
        for t in tasks
    )


def validate_plan(
    *,
    ctx: PlanningContext | None,
    design: DesignDraft | None,
    tasks: list[TaskDraft],
    schedule: ScheduleResult,
    max_task_hours: float = 8.0,
    require_deliverables: bool = True,
    strict: bool = True,
) -> ValidationReport:
    """Run all deterministic validators and return a structured ValidationReport."""
    issues: list[ValidationIssue] = []
    checks_run: list[str] = []

    def add(
        code: str,
        category: str,
        severity: str,
        message: str,
        *,
        task_keys: list[str] | None = None,
        refs: list[str] | None = None,
        suggested_fix: str = "",
    ) -> None:
        issues.append(ValidationIssue(
            code=code,
            category=category,  # type: ignore[arg-type]
            severity=severity,  # type: ignore[arg-type]
            message=message,
            task_keys=task_keys or [],
            refs=refs or [],
            suggested_fix=suggested_fix,
        ))

    # --- 1. Context completeness / team info / upstream failures ---
    checks_run.append("context_completeness")
    if ctx is not None:
        if not ctx.team_info_known:
            add(
                "CTX_MISSING_TEAM",
                "capacity",
                "warning",
                "Team member count or individual availability is missing; resource feasibility cannot be verified.",
                suggested_fix="Provide team_members or members + hours_per_person.",
            )
        for fail in ctx.failed_upstream_runs:
            add(
                "CTX_FAILED_UPSTREAM",
                "evidence",
                "warning",
                f"Upstream run failed and was NOT treated as compliant: {fail}",
            )
        for cf in ctx.conflicts:
            add(
                f"CTX_CONFLICT_{cf.id}",
                "rulebook",
                cf.severity,
                f"Upstream conflict ({cf.topic}): {cf.description}",
                refs=[cf.source_a, cf.source_b],
                suggested_fix="Resolve contradiction explicitly in design constraints_applied.",
            )

    # --- 2. Dependencies & Schedule infeasibilities ---
    checks_run.append("dependencies_and_schedule")
    for inf in schedule.infeasibilities:
        cat = "dependencies" if inf.code in ("DEPENDENCY_CYCLE", "UNKNOWN_DEPENDENCY", "DUPLICATE_TASK_KEY") else (
            "capacity" if inf.code in ("CAPACITY_EXCEEDED", "RESERVE_INTRUDED", "MEMBER_OVERLOADED") else "schedule"
        )
        add(
            f"SCHED_{inf.code}",
            cat,
            "error",
            f"{inf.reason}" + (f" ({inf.details})" if inf.details else ""),
            suggested_fix="Rebalance owners, cut non-essential scope, or adjust capacity/deadline.",
        )

    # --- 3. Task decomposition quality ---
    checks_run.append("task_quality")
    seen_titles: dict[str, str] = {}
    for t in tasks:
        if not t.acceptance.strip():
            add(
                "TASK_NO_ACCEPTANCE",
                "tasks",
                "error",
                f"Task {t.key} ({t.title}) has no acceptance criterion.",
                task_keys=[t.key],
                suggested_fix="Add a concrete, checkable acceptance criterion.",
            )
        if strict and not t.owner.strip():
            add(
                "TASK_NO_OWNER",
                "tasks",
                "error",
                f"Task {t.key} ({t.title}) has no assigned owner.",
                task_keys=[t.key],
                suggested_fix="Assign an owner ID (e.g. M1) or explicit shared ownership.",
            )
        nt = _norm(t.title)
        if nt in seen_titles:
            add(
                "TASK_DUPLICATE",
                "tasks",
                "error",
                f"Task {t.key} duplicates task {seen_titles[nt]} title: '{t.title}'.",
                task_keys=[seen_titles[nt], t.key],
                suggested_fix="Merge or rename duplicate tasks into distinct outcomes.",
            )
        else:
            seen_titles[nt] = t.key
        if _VAGUE_TITLE_RE.match(t.title.strip()):
            add(
                "TASK_VAGUE",
                "tasks",
                "warning",
                f"Task {t.key} title '{t.title}' is too vague; decompose into verifiable outcomes.",
                task_keys=[t.key],
            )
        if t.hours is not None and t.hours > max_task_hours:
            add(
                "TASK_OVERSIZED",
                "tasks",
                "warning",
                f"Task {t.key} ({t.title}) is {t.hours:g}h (> {max_task_hours:g}h limit); consider splitting.",
                task_keys=[t.key],
                suggested_fix="Split into smaller atomic tasks with independent checks.",
            )
        if strict and t.category in ("implementation", "security") and not t.required_tests:
            add(
                "TASK_NO_TESTS",
                "tasks",
                "warning",
                f"Task {t.key} ({t.title}) lists no required_tests.",
                task_keys=[t.key],
            )

    # --- 4. Rulebook compliance & unassessed rules ---
    checks_run.append("rulebook_constraints")
    if ctx is not None:
        for r in ctx.rules:
            if r.status == "unassessed":
                add(
                    f"RULE_UNASSESSED_{r.id}",
                    "rulebook",
                    "warning",
                    f"Rule {r.id} is unassessed and remains unresolved: {r.text}",
                    refs=[r.id],
                    suggested_fix="Keep rule explicitly tracked until verified against the design.",
                )
            elif r.status == "violation" and r.disqualifying:
                applied_blob = " ".join((design.constraints_applied if design else []) + (design.excluded_scope if design else []))
                if r.id.casefold() not in applied_blob.casefold():
                    add(
                        f"RULE_BREAK_UNADDRESSED_{r.id}",
                        "rulebook",
                        "error",
                        f"Disqualifying rule {r.id} was marked as a violation, but design does not record addressing it in constraints_applied or excluded_scope.",
                        refs=[r.id],
                        suggested_fix=f"Record {r.id} in constraints_applied and remove violating scope.",
                    )

        if ctx.paid_services_prohibited:
            all_text_blobs: list[tuple[str, str]] = []
            if design:
                all_text_blobs.append(("design", f"{design.summary} {' '.join(design.external_dependencies)} {' '.join(design.interfaces)}"))
            for t in tasks:
                all_text_blobs.append((t.key, f"{t.title} {t.description} {t.acceptance}"))
            for src_label, blob in all_text_blobs:
                m = _PAID_VENDOR_RE.search(blob)
                if m:
                    # Allow explicit negation like "avoid Google Maps API" / "replace paid API".
                    ctx_win = blob[max(0, m.start() - 25):m.end() + 15]
                    if re.search(r"\b(no|not|avoid|drop|replace|without|ban|instead of|never|non-)\b", ctx_win, re.IGNORECASE):
                        continue
                    add(
                        "RULE_PAID_SERVICE",
                        "rulebook",
                        "error",
                        f"Prohibited paid service reference '{m.group(0)}' found in {src_label}.",
                        task_keys=[src_label] if src_label != "design" else [],
                        suggested_fix="Replace with a free/open-source/local alternative.",
                    )

    # --- 5. Scope & deferred/rejected feature leakage ---
    checks_run.append("scope_and_deferred_leakage")
    excluded_items: list[tuple[str, str, list[str]]] = []
    if ctx is not None:
        for si in ctx.scope_items:
            if si.status in ("deferred", "rejected"):
                kws = [k.casefold() for k in si.keywords if k.strip()] or [
                    w for w in _words(si.title) if len(w) >= 4
                ]
                excluded_items.append((si.id, si.title, kws))
            elif si.status == "blocked" and not si.resolution_condition.strip():
                add(
                    f"SCOPE_BLOCKED_NO_CONDITION_{si.id}",
                    "scope",
                    "warning",
                    f"Blocked feature '{si.title}' ({si.id}) has no explicit resolution_condition.",
                    refs=[si.id],
                )
            elif si.status == "included":
                # Check requirement coverage by tasks/design.
                covered = any(
                    si.id in t.requirement_refs
                    or len(_words(si.title) & _words(f"{t.title} {t.description}")) >= 2
                    for t in tasks
                )
                if not covered:
                    add(
                        f"SCOPE_UNCOVERED_{si.id}",
                        "scope",
                        "error",
                        f"Included requirement {si.id} ('{si.title}') is not covered by any task.",
                        refs=[si.id],
                        suggested_fix=f"Add implementation and verification task(s) referencing {si.id}.",
                    )

    if design:
        for ex in design.excluded_scope:
            kws = [w for w in _words(ex) if len(w) >= 4]
            if kws:
                excluded_items.append(("excluded", ex, kws))

    for ex_id, ex_title, kws in excluded_items:
        if not kws:
            continue
        for t in tasks:
            blob = f"{t.title} {t.description}".casefold()
            # Avoid flagging explicit removal/exclusion/avoidance tasks.
            if re.search(r"\b(remove|drop|exclude|defer|do not build|without|disable)\b", blob):
                continue
            hits = [kw for kw in kws if re.search(rf"\b{re.escape(kw)}\b", blob)]
            needed = 1 if len(kws) == 1 else 2
            if len(hits) >= needed:
                add(
                    "SCOPE_DEFERRED_LEAK",
                    "scope",
                    "error",
                    f"Task {t.key} ('{t.title}') appears to reintroduce deferred/rejected/excluded scope '{ex_title}' (matched: {', '.join(hits)}).",
                    task_keys=[t.key],
                    refs=[ex_id],
                    suggested_fix=f"Remove {t.key} or replace it with an approved in-scope alternative.",
                )

    # --- 6. Scrutiny blocker acknowledgement ---
    if ctx is not None:
        blockers = [f for f in ctx.scrutiny_findings if f.severity == "blocker"]
        if blockers and design is not None:
            applied = [x.strip() for x in design.constraints_applied if x.strip()]
            excluded = [x.strip() for x in design.excluded_scope if x.strip()]
            if not applied and not excluded:
                add(
                    "SCRUTINY_BLOCKERS_UNADDRESSED",
                    "rulebook",
                    "error",
                    f"{len(blockers)} upstream scrutiny blocker(s) were supplied, but design recorded no constraints_applied or excluded_scope.",
                    refs=[b.id for b in blockers],
                    suggested_fix="Record each blocker ID in constraints_applied and list dropped features in excluded_scope.",
                )

    # --- 7. Deliverables (testing, deployment, demo) ---
    checks_run.append("deliverables")
    if require_deliverables and strict:
        if not _has_deliverable(tasks, "testing", _TEST_TASK_RE):
            add(
                "DELIV_MISSING_TESTING",
                "deliverables",
                "error",
                "Plan includes no testing or verification task.",
                suggested_fix="Add explicit unit/integration/security testing tasks.",
            )
        if not _has_deliverable(tasks, "deployment", _DEPLOY_TASK_RE):
            add(
                "DELIV_MISSING_DEPLOYMENT",
                "deliverables",
                "error",
                "Plan includes no deployment or hosting task.",
                suggested_fix="Add a deployment task with live-environment acceptance check.",
            )
        if not _has_deliverable(tasks, "demo", _DEMO_TASK_RE):
            add(
                "DELIV_MISSING_DEMO",
                "deliverables",
                "error",
                "Plan includes no demonstration or final submission task.",
                suggested_fix="Add a demo/video/submission preparation task before the deadline.",
            )
        if ctx is not None:
            for d_txt in ctx.mandatory_deliverables:
                d_words = _words(d_txt)
                if not d_words:
                    continue
                if not any(len(d_words & _words(f"{t.title} {t.description} {t.acceptance}")) >= 1 for t in tasks):
                    add(
                        "DELIV_UNCOVERED",
                        "deliverables",
                        "warning",
                        f"Mandatory deliverable may lack a task: {d_txt}",
                    )

    # --- 8. Architecture <-> Task & API <-> Task consistency ---
    checks_run.append("architecture_consistency")
    if design is not None:
        comp_names = [c.name for c in design.components if c.name.strip()]
        for cname in comp_names:
            cn_low = cname.casefold()
            has_task = any(
                cn_low in [r.casefold() for r in t.component_refs]
                or cn_low in f"{t.title} {t.description}".casefold()
                for t in tasks
            )
            if strict and not has_task:
                add(
                    "ARCH_COMPONENT_ORPHAN",
                    "architecture",
                    "error",
                    f"Architecture component '{cname}' has no implementation task.",
                    refs=[cname],
                    suggested_fix=f"Add task(s) referencing component '{cname}' or remove unused component.",
                )
        for ep in design.api_contracts:
            ep_path = ep.path.strip()
            ep_toks = _words(f"{ep_path} {ep.purpose}")
            has_ep_task = any(
                ep_path.casefold() in f"{t.title} {t.description} {t.acceptance}".casefold()
                or (len(ep_toks) > 0 and len(ep_toks & _words(f"{t.title} {t.description}")) >= min(2, len(ep_toks)))
                for t in tasks
            )
            if strict and not has_ep_task:
                add(
                    "ARCH_API_UNIMPLEMENTED",
                    "architecture",
                    "error",
                    f"API contract endpoint '{ep.method} {ep_path}' has no matching implementation task.",
                    refs=[f"{ep.method} {ep_path}"],
                    suggested_fix=f"Add a task implementing and testing {ep.method} {ep_path}.",
                )
        for ent in design.data_entities:
            if strict and (not ent.purpose.strip() or not ent.retention.strip()):
                add(
                    "DATA_MISSING_LIFECYCLE",
                    "architecture",
                    "warning",
                    f"Data entity '{ent.name}' is missing explicit purpose or retention/lifecycle.",
                    refs=[ent.name],
                    suggested_fix="Specify purpose, retention, expiry_behavior, and pii_classification.",
                )
            if _ZERO_EXPIRED_RE.search(f"{ent.expiry_behavior} {ent.retention}"):
                add(
                    "DATA_EXPIRED_TREATED_AS_ZERO",
                    "architecture",
                    "error",
                    f"Data entity '{ent.name}' appears to treat expired/missing data as zero/empty instead of UNKNOWN.",
                    refs=[ent.name],
                    suggested_fix="Represent expired or missing observations explicitly as UNKNOWN/null.",
                )
        # Check tasks for orphan references when design & requirements are populated.
        if strict and (comp_names or (ctx and any(s.status == "included" for s in ctx.scope_items))):
            for t in tasks:
                if t.category in ("setup", "testing", "deployment", "demo", "documentation"):
                    continue
                if not t.component_refs and not t.requirement_refs:
                    add(
                        "TASK_NO_REQUIREMENT_OR_COMPONENT",
                        "deliverables",
                        "warning",
                        f"Task {t.key} ('{t.title}') links to no requirement_refs or component_refs.",
                        task_keys=[t.key],
                    )

    # Check task descriptions/acceptance for unsafe expired->zero assumptions.
    for t in tasks:
        if _ZERO_EXPIRED_RE.search(f"{t.title} {t.description} {t.acceptance}"):
            add(
                "TASK_EXPIRED_TREATED_AS_ZERO",
                "architecture",
                "error",
                f"Task {t.key} ('{t.title}') appears to treat expired/missing state as zero instead of UNKNOWN.",
                task_keys=[t.key],
                suggested_fix="Return an explicit UNKNOWN state when observations expire or are missing.",
            )

    # --- 9. Privacy, security, and anonymous token lifecycle ---
    checks_run.append("privacy_and_tokens")
    if design is not None and design.privacy_spec is not None:
        ps = design.privacy_spec
        for claim in ps.claims + [ps.pii_handling, ps.logging_notes]:
            if claim and _FALSE_STORAGE_RE.search(claim):
                add(
                    "PRIVACY_FALSE_ASSURANCE",
                    "privacy",
                    "error",
                    f"Unsafe privacy claim detected: '{claim[:140]}'.",
                    suggested_fix="Describe temporary storage honestly as storage and do not equate anonymous IDs with zero privacy risk.",
                )
        if ps.uses_anonymous_or_temp_tokens:
            lc = ps.token_lifecycle
            required_fields = (
                "generation", "storage", "lifetime", "expiry_handling",
                "duplicate_prevention", "rate_limiting", "retention",
                "logging_behavior", "pii_handling", "security_boundary",
            )
            missing = [f for f in required_fields if lc is None or not getattr(lc, f, "").strip()]
            if missing:
                add(
                    "PRIVACY_TOKEN_LIFECYCLE_INCOMPLETE",
                    "privacy",
                    "error",
                    f"Anonymous/temporary token lifecycle missing required field(s): {', '.join(missing)}.",
                    suggested_fix="Define all token lifecycle fields explicitly in privacy_spec.token_lifecycle.",
                )
            has_sec_test = any(
                (t.category in ("testing", "security") or _TEST_TASK_RE.search(t.title))
                and _SECURITY_TEST_RE.search(f"{t.title} {t.description} {t.acceptance} {' '.join(t.required_tests)}")
                for t in tasks
            )
            if strict and not has_sec_test:
                add(
                    "PRIVACY_MISSING_SECURITY_TESTS",
                    "privacy",
                    "error",
                    "System uses anonymous/temporary tokens but lacks security/token-expiry acceptance tests.",
                    suggested_fix="Add a task testing token expiry, duplicate prevention, and rate limiting.",
                )

    # --- 10. Evidence traceability ---
    checks_run.append("evidence_traceability")
    if ctx is not None and ctx.evidence_index:
        known_refs = {e.ref_id for e in ctx.evidence_index}
        if design is not None:
            for c in design.components:
                if strict and not c.evidence_refs and not c.assumption_note.strip():
                    add(
                        "EVID_ARCH_UNGROUNDED",
                        "evidence",
                        "warning",
                        f"Component '{c.name}' has no evidence_refs and no explicit assumption_note.",
                        refs=[c.name],
                    )
                for r in c.evidence_refs:
                    if not r.lower().startswith("assumption") and known_refs and r not in known_refs:
                        add(
                            "EVID_UNKNOWN_REF",
                            "evidence",
                            "warning",
                            f"Component '{c.name}' references unknown evidence ID '{r}'.",
                            refs=[r],
                        )
            for rk in design.structured_risks:
                if not rk.evidence_refs and rk.probability != "unknown":
                    add(
                        "EVID_RISK_UNGROUNDED",
                        "evidence",
                        "warning",
                        f"Risk {rk.id} has no evidence_refs (or mark probability='unknown').",
                        refs=[rk.id],
                    )

    error_count = sum(1 for i in issues if i.severity == "error")
    warning_count = sum(1 for i in issues if i.severity == "warning")
    info_count = sum(1 for i in issues if i.severity == "info")
    if error_count > 0:
        status: PlanStatus = "invalid"
    elif warning_count > 0:
        status = "partially_valid"
    else:
        status = "valid"

    return ValidationReport(
        status=status,
        passed=error_count == 0,
        error_count=error_count,
        warning_count=warning_count,
        info_count=info_count,
        issues=issues,
        checks_run=checks_run,
    )


def compute_plan_metrics(
    *,
    ctx: PlanningContext | None,
    design: DesignDraft | None,
    tasks: list[TaskDraft],
    schedule: ScheduleResult,
    report: ValidationReport,
    revision_count: int = 0,
    revision_succeeded: bool | None = None,
) -> PlanMetrics:
    """Compute all 13 deterministic planning quality metrics."""
    n = len(tasks)
    if n == 0:
        return PlanMetrics(
            constraint_satisfaction_rate=0.0,
            requirement_coverage=0.0,
            task_ownership_coverage=0.0,
            dependency_validity=0.0,
            schedule_feasibility=0.0,
            resource_allocation_validity=0.0,
            evidence_traceability=0.0,
            architecture_task_consistency=0.0,
            acceptance_criteria_coverage=0.0,
            deferred_feature_leakage=0,
            mandatory_deliverable_coverage=0.0,
            validation_failure_count=report.error_count,
            revision_count=revision_count,
            revision_succeeded=revision_succeeded,
        )

    owner_ok = sum(1 for t in tasks if t.owner.strip()) / n
    accept_ok = sum(1 for t in tasks if t.acceptance.strip()) / n

    dep_errors = any(
        i.category == "dependencies" and i.severity == "error" for i in report.issues
    )
    res_errors = any(
        i.code in ("SCHED_CAPACITY_EXCEEDED", "SCHED_RESERVE_INTRUDED", "SCHED_MEMBER_OVERLOADED", "SCHED_UNKNOWN_OWNER")
        for i in report.issues
    )
    arch_errors = sum(1 for i in report.issues if i.category == "architecture" and i.severity == "error")
    leak_count = sum(1 for i in report.issues if i.code == "SCOPE_DEFERRED_LEAK")

    included = [s for s in (ctx.scope_items if ctx else []) if s.status == "included"]
    uncovered_req = sum(1 for i in report.issues if i.code.startswith("SCOPE_UNCOVERED_"))
    req_cov = (len(included) - uncovered_req) / len(included) if included else 1.0

    # Mandatory deliverables: testing, deployment, demo.
    deliv_hits = sum([
        _has_deliverable(tasks, "testing", _TEST_TASK_RE),
        _has_deliverable(tasks, "deployment", _DEPLOY_TASK_RE),
        _has_deliverable(tasks, "demo", _DEMO_TASK_RE),
    ])
    deliv_cov = deliv_hits / 3.0

    # Evidence traceability across components + tasks.
    comp_count = len(design.components) if design else 0
    if comp_count:
        grounded_comp = sum(
            1 for c in (design.components if design else [])
            if c.evidence_refs or c.assumption_note.strip()
        )
        ev_trace = grounded_comp / comp_count
    else:
        ev_trace = sum(1 for t in tasks if t.evidence_refs) / n

    total_checks = max(1, len(report.checks_run))
    failed_cats = len({i.category for i in report.issues if i.severity == "error"})
    constraint_rate = max(0.0, (total_checks - failed_cats) / total_checks)

    arch_denom = max(1, (len(design.components) + len(design.api_contracts)) if design else 1)
    arch_cons = max(0.0, (arch_denom - arch_errors) / arch_denom)

    return PlanMetrics(
        constraint_satisfaction_rate=round(constraint_rate, 3),
        requirement_coverage=round(max(0.0, req_cov), 3),
        task_ownership_coverage=round(owner_ok, 3),
        dependency_validity=0.0 if dep_errors else 1.0,
        schedule_feasibility=1.0 if schedule.feasible else 0.0,
        resource_allocation_validity=0.0 if res_errors else 1.0,
        evidence_traceability=round(ev_trace, 3),
        architecture_task_consistency=round(arch_cons, 3),
        acceptance_criteria_coverage=round(accept_ok, 3),
        deferred_feature_leakage=leak_count,
        mandatory_deliverable_coverage=round(deliv_cov, 3),
        validation_failure_count=report.error_count,
        revision_count=revision_count,
        revision_succeeded=revision_succeeded,
    )


def build_revision_feedback(report: ValidationReport, schedule: ScheduleResult) -> str:
    """Turn deterministic validation failures into concise, actionable revision feedback."""
    lines = [
        f"Validation status: {report.status} ({report.error_count} error(s), {report.warning_count} warning(s)).",
        "Fix every ERROR below without shrinking estimates artificially or dropping mandatory deliverables:",
    ]
    for iss in report.issues:
        if iss.severity not in ("error", "warning"):
            continue
        t_txt = f" [tasks: {', '.join(iss.task_keys)}]" if iss.task_keys else ""
        fix_txt = f" Fix: {iss.suggested_fix}" if iss.suggested_fix else ""
        lines.append(f"- [{iss.severity.upper()}] {iss.code}{t_txt}: {iss.message}{fix_txt}")
    if schedule.member_allocations:
        lines.append("Current member allocations:")
        for ma in schedule.member_allocations:
            lines.append(
                f"- {ma.member_id} ({ma.name}): {ma.allocated_person_hours:g}h / {ma.available_hours:g}h"
                + (" [OVERLOADED]" if ma.overloaded else "")
            )
    return "\n".join(lines)


def diff_plan_versions(previous: dict[str, Any] | None, current: dict[str, Any]) -> PlanVersionDiff | None:
    """Compare a previous saved plan record with the new plan record."""
    if not previous:
        return None
    prev_tasks = {
        _norm(str(t.get("title") or "")): t
        for t in (previous.get("tasks") or [])
        if isinstance(t, dict) and t.get("title")
    }
    curr_tasks = {
        _norm(str(t.get("title") or "")): t
        for t in (current.get("tasks") or [])
        if isinstance(t, dict) and t.get("title")
    }
    added = [str(curr_tasks[k]["title"]) for k in curr_tasks if k not in prev_tasks]
    removed = [str(prev_tasks[k]["title"]) for k in prev_tasks if k not in curr_tasks]
    modified: list[str] = []
    for k in curr_tasks:
        if k in prev_tasks:
            pt, ct = prev_tasks[k], curr_tasks[k]
            if pt.get("hours") != ct.get("hours") or pt.get("owner") != ct.get("owner") or pt.get("acceptance") != ct.get("acceptance"):
                modified.append(str(ct["title"]))

    hours_delta = round(float(current.get("total_hours") or 0.0) - float(previous.get("total_hours") or 0.0), 2)
    prev_excl = set(previous.get("excluded_scope") or [])
    curr_excl = set(current.get("excluded_scope") or [])
    scope_changes: list[str] = []
    for x in sorted(curr_excl - prev_excl):
        scope_changes.append(f"+ excluded: {x}")
    for x in sorted(prev_excl - curr_excl):
        scope_changes.append(f"- no longer excluded: {x}")

    prev_comps = {
        c.get("name") for c in ((previous.get("design") or {}).get("components") or [])
        if isinstance(c, dict) and c.get("name")
    }
    curr_comps = {
        c.get("name") for c in ((current.get("design") or {}).get("components") or [])
        if isinstance(c, dict) and c.get("name")
    }
    arch_changes: list[str] = []
    for c in sorted(curr_comps - prev_comps):
        arch_changes.append(f"+ component: {c}")
    for c in sorted(prev_comps - curr_comps):
        arch_changes.append(f"- component: {c}")

    summary = (
        f"Compared to {previous.get('run_id', 'previous')}: "
        f"+{len(added)} / -{len(removed)} / ~{len(modified)} task(s), "
        f"hours delta {hours_delta:+g}h."
    )
    return PlanVersionDiff(
        previous_run_id=str(previous.get("run_id") or ""),
        added_tasks=added,
        removed_tasks=removed,
        modified_tasks=modified,
        hours_delta=hours_delta,
        scope_changes=scope_changes,
        architecture_changes=arch_changes,
        summary=summary,
    )
