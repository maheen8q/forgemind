"""Render human-readable Markdown strictly from structured Planning Pydantic models."""

from __future__ import annotations

from .planning_schemas import (
    DesignDraft,
    PlanMetrics,
    PlanningContext,
    PlanStatus,
    PlanVersionDiff,
    RevisionAttempt,
    ScheduleResult,
    Task,
    TaskDraft,
    ValidationReport,
)


def render_plan_markdown(
    *,
    run_id: str,
    goal: str,
    plan_status: PlanStatus,
    design: DesignDraft | None,
    created: list[Task],
    draft_tasks: list[TaskDraft],
    kept_done_ids: list[int],
    warnings: list[str],
    ctx: PlanningContext | None = None,
    schedule: ScheduleResult | None = None,
    report: ValidationReport | None = None,
    metrics: PlanMetrics | None = None,
    revisions: list[RevisionAttempt] | None = None,
    version_diff: PlanVersionDiff | None = None,
    unresolved_issues: list[str] | None = None,
    answered_by: str = "",
    tokens: int = 0,
    seconds: float = 0.0,
    enhanced: bool = False,
) -> str:
    """Produce structured Markdown purely from validated data objects."""
    lines = ["# ForgeMind plan", "", f"**Goal:** {goal}", ""]
    if enhanced:
        lines += [f"**Status:** `{plan_status}`", ""]

    if ctx is not None:
        lines.append("## Project Context Summary")
        if ctx.team_members:
            members_txt = ", ".join(f"{m.id} ({m.name}: {m.available_hours:g}h)" for m in ctx.team_members)
            lines.append(f"- **Team:** {members_txt}")
        if ctx.total_person_hours is not None:
            lines.append(f"- **Total capacity:** {ctx.total_person_hours:g} person-hours")
        if ctx.reserve_hours is not None:
            lines.append(f"- **Contingency reserve:** {ctx.reserve_hours:g} person-hours")
        if ctx.elapsed_hours is not None:
            lines.append(f"- **Elapsed window:** {ctx.elapsed_hours:g}h")
        if ctx.absolute_deadline:
            lines.append(f"- **Deadline:** {ctx.absolute_deadline}")
        if ctx.upstream_run_ids:
            lines.append(f"- **Upstream runs:** {', '.join(ctx.upstream_run_ids)}")
        if ctx.conflicts:
            lines += ["", "### Upstream Conflicts"]
            for cf in ctx.conflicts:
                lines.append(f"- **[{cf.severity}] {cf.id} ({cf.topic}):** {cf.description}")
        if ctx.uncertainties:
            lines += ["", "### Preserved Uncertainties"]
            for u in ctx.uncertainties:
                lines.append(f"- {u}")
        if ctx.scope_items:
            lines += ["", "### Feature Scope Registry"]
            for si in ctx.scope_items:
                cond = f" — unblock: {si.resolution_condition}" if si.resolution_condition else ""
                lines.append(f"- **{si.id}** `[{si.status}]`: {si.title}{cond}")
        if ctx.rules:
            lines += ["", "### Rulebook Constraints"]
            for r in ctx.rules:
                disq = " [disqualifying]" if r.disqualifying else ""
                note = f" — {r.assessment_note}" if r.assessment_note else ""
                lines.append(f"- **{r.id}**{disq} `({r.status})`: {r.text}{note}")
        lines.append("")

    if design:
        lines += ["## Design", design.summary, ""]
        if design.components:
            lines.append("### Components")
            for c in design.components:
                deps = f" (depends on: {', '.join(c.dependencies)})" if c.dependencies else ""
                ev = f" [refs: {', '.join(c.evidence_refs)}]" if c.evidence_refs else ""
                note = f" (assumption: {c.assumption_note})" if c.assumption_note else ""
                lines.append(f"- **{c.name}**{deps}: {c.responsibility}{ev}{note}")
            lines.append("")
        for heading, items in (
            ("Interfaces", design.interfaces),
            ("Data", design.data),
            ("Risks", design.risks),
            ("Security Boundaries", design.security_boundaries),
            ("External Dependencies", design.external_dependencies),
            ("Operational Assumptions", design.operational_assumptions),
            ("Excluded Scope", design.excluded_scope),
            ("Constraints Applied", design.constraints_applied),
        ):
            if items:
                lines += [f"### {heading}", *[f"- {item}" for item in items], ""]
        if design.api_contracts:
            lines.append("### API Contracts")
            for ep in design.api_contracts:
                states = f" | states: {', '.join(ep.states_exposed)}" if ep.states_exposed else ""
                lines.append(f"- `{ep.method} {ep.path}`: {ep.purpose}{states}")
            lines.append("")
        if design.data_entities:
            lines.append("### Data Entities & Lifecycle")
            for ent in design.data_entities:
                lines.append(
                    f"- **{ent.name}** ({ent.storage_kind}, PII: {ent.pii_classification}): "
                    f"{ent.purpose} | retention: {ent.retention} | expiry: {ent.expiry_behavior}"
                )
            lines.append("")
        if design.privacy_spec and design.privacy_spec.token_lifecycle:
            lc = design.privacy_spec.token_lifecycle
            lines += [
                "### Privacy & Token Lifecycle",
                f"- **Generation:** {lc.generation}",
                f"- **Storage:** {lc.storage}",
                f"- **Lifetime:** {lc.lifetime}",
                f"- **Expiry handling:** {lc.expiry_handling}",
                f"- **Duplicate prevention:** {lc.duplicate_prevention}",
                f"- **Rate limiting:** {lc.rate_limiting}",
                f"- **Retention:** {lc.retention}",
                f"- **Logging:** {lc.logging_behavior}",
                f"- **PII handling:** {lc.pii_handling}",
                f"- **Security boundary:** {lc.security_boundary}",
                "",
            ]
        if design.structured_risks:
            lines.append("### Structured Risks")
            for rk in design.structured_risks:
                lines.append(
                    f"- **{rk.id}** [{rk.severity}, p={rk.probability}, impact={rk.impact}]: "
                    f"{rk.description} | mitigation: {rk.mitigation} | owner: {rk.owner}"
                )
            lines.append("")

    if warnings:
        lines += ["## Warnings", *[f"- {w}" for w in warnings], ""]

    lines.append("## Tasks")
    if kept_done_ids:
        lines.append(f"_Preserved {len(kept_done_ids)} done task(s): {', '.join(map(str, kept_done_ids))}._")
    if created:
        for t in created:
            needs = f" (after {', '.join(map(str, t.depends_on))})" if t.depends_on else ""
            hrs = f" [{t.hours:g}h]" if t.hours is not None else ""
            owner = f" @{t.owner}" if t.owner else ""
            lines += [f"- **{t.id}. {t.title}**{hrs}{owner}{needs}", f"  - Done when: {t.acceptance}"]
            if t.required_tests:
                lines.append(f"  - Tests: {', '.join(t.required_tests)}")
    else:
        for td in draft_tasks:
            needs = f" (after {', '.join(td.depends_on)})" if td.depends_on else ""
            hrs = f" [{td.hours:g}h]" if td.hours is not None else ""
            owner = f" @{td.owner}" if td.owner else ""
            lines += [f"- **{td.key}. {td.title}**{hrs}{owner}{needs}", f"  - Done when: {td.acceptance}"]

    if schedule is not None:
        lines += [
            "",
            "## Schedule & Resource Allocation",
            f"- **Feasible:** {'yes' if schedule.feasible else 'NO'}",
            f"- **Planned effort:** {schedule.total_person_hours:g} person-hours",
            f"- **Contingency reserve:** {schedule.contingency_reserve_hours:g} person-hours",
            f"- **Makespan:** {schedule.makespan_hours:g} elapsed hours",
            f"- **Critical path:** {' -> '.join(schedule.critical_path)} ({schedule.critical_path_hours:g}h)",
        ]
        if schedule.member_allocations:
            lines += ["", "### Member Allocations"]
            for ma in schedule.member_allocations:
                flag = " **[OVERLOADED]**" if ma.overloaded else ""
                lines.append(
                    f"- **{ma.member_id} ({ma.name}):** {ma.allocated_person_hours:g}h / "
                    f"{ma.available_hours:g}h ({int(ma.utilization_ratio * 100)}%){flag}"
                )
        if schedule.scheduled_tasks:
            lines += ["", "### Timeline"]
            for st in schedule.scheduled_tasks:
                cp = " [CP]" if st.on_critical_path else ""
                par = " [parallel]" if st.is_parallel else ""
                lines.append(
                    f"- `h{st.start_hour:g}-h{st.end_hour:g}` **{st.key}** ({st.owner}, "
                    f"{st.person_hours:g}ph / {st.elapsed_hours:g}eh){cp}{par}: {st.title}"
                )
        if schedule.integration_checkpoints:
            lines += ["", "### Integration Checkpoints"]
            for cp in schedule.integration_checkpoints:
                lines.append(f"- `h{cp.hour:g}` {cp.label} ({', '.join(cp.task_keys)})")
        if schedule.infeasibilities:
            lines += ["", "### Infeasibilities"]
            for inf in schedule.infeasibilities:
                lines.append(f"- **[{inf.code}]** {inf.reason}")

    if report is not None:
        lines += [
            "",
            "## Validation Report",
            f"- **Status:** `{report.status}` | **Errors:** {report.error_count} | **Warnings:** {report.warning_count}",
        ]
        for iss in report.issues:
            lines.append(f"- **[{iss.severity.upper()}] {iss.code}** ({iss.category}): {iss.message}")

    if revisions:
        lines += ["", "## Revision History"]
        for rv in revisions:
            status_txt = f"FAILED ({rv.error})" if rv.failed else f"{rv.status_before} -> {rv.status_after}"
            lines.append(f"- Attempt {rv.attempt}: {status_txt} (errors {rv.errors_before} -> {rv.errors_after})")

    if metrics is not None:
        lines += [
            "",
            "## Quality Metrics",
            f"- Constraint satisfaction: {metrics.constraint_satisfaction_rate:.0%}",
            f"- Requirement coverage: {metrics.requirement_coverage:.0%}",
            f"- Ownership coverage: {metrics.task_ownership_coverage:.0%}",
            f"- Evidence traceability: {metrics.evidence_traceability:.0%}",
            f"- Architecture-task consistency: {metrics.architecture_task_consistency:.0%}",
            f"- Acceptance criteria coverage: {metrics.acceptance_criteria_coverage:.0%}",
            f"- Deliverable coverage: {metrics.mandatory_deliverable_coverage:.0%}",
            f"- Deferred feature leakage: {metrics.deferred_feature_leakage}",
        ]

    if version_diff is not None:
        lines += ["", "## Changes Since Previous Plan", version_diff.summary]

    if unresolved_issues:
        lines += ["", "## Unresolved Issues", *[f"- {u}" for u in unresolved_issues]]

    lines += [
        "", "---",
        f"run={run_id} model={answered_by} tokens={tokens} seconds={seconds:.0f}",
    ]
    return "\n".join(lines) + "\n"
