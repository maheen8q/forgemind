"""Render human-readable Markdown strictly from structured Planning Pydantic models."""

from __future__ import annotations

import re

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

_GOAL_SUMMARY_MAX = 260
_HEADING_PREFIX_RE = re.compile(r"^#{1,6}\s+")
_FENCE_RUN_RE = re.compile(r"`{3,}")


def _clean_title(text: str) -> str:
    line = _HEADING_PREFIX_RE.sub("", text.strip())
    line = re.sub(r"[*_`]+", "", line).strip()
    return " ".join(line.split())


def _resolve_title(project: str, goal: str) -> str:
    cleaned_project = _clean_title(project)
    if cleaned_project:
        return cleaned_project
    for raw_line in goal.splitlines():
        candidate = _clean_title(raw_line)
        if candidate and not candidate.startswith(("```", "---", "|", ">", "http")):
            if len(candidate) <= 72:
                return candidate
            return candidate[:69].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."
    return "Implementation plan"


def _is_long_or_multiline_goal(goal: str) -> bool:
    stripped = goal.strip()
    return ("\n" in stripped) or (len(stripped) > _GOAL_SUMMARY_MAX)


def _summarize_goal(goal: str, title: str) -> str:
    """Extract a concise readable goal summary without flattening diagrams or trees."""
    stripped = goal.strip()
    if not _is_long_or_multiline_goal(stripped):
        return " ".join(stripped.split())

    chunks: list[str] = []
    for raw_line in stripped.splitlines():
        line = raw_line.strip()
        if not line:
            if chunks:
                break
            continue
        # Skip code fences, diagrams, directory trees, tables, and bare headings matching title.
        if line.startswith(("```", "~~~", "|", "├", "└", "│", "┌", "─")):
            if chunks:
                break
            continue
        if "──►" in line or "-->" in line or "──" in line:
            if chunks:
                break
            continue
        plain = _clean_title(line.lstrip("> ").lstrip("-* "))
        if not plain:
            continue
        if title and plain.casefold() == title.casefold() and not chunks:
            continue
        if plain.lower().startswith("status:") and chunks:
            break
        chunks.append(plain)
        if sum(len(c) for c in chunks) >= _GOAL_SUMMARY_MAX:
            break

    summary = " ".join(chunks) if chunks else " ".join(stripped.split())
    # Strip repeated project title prefix if pasted as "Project Name Description..."
    if title and summary.casefold().startswith(title.casefold() + " "):
        remainder = summary[len(title):].lstrip(" :-—")
        if remainder:
            summary = remainder
    if len(summary) > _GOAL_SUMMARY_MAX:
        cut = summary[: _GOAL_SUMMARY_MAX - 3]
        if "." in cut[80:]:
            summary = cut[: cut.rfind(".") + 1]
        else:
            summary = cut.rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."
    return summary


def _fence_for(text: str) -> str:
    runs = [len(m.group(0)) for m in _FENCE_RUN_RE.finditer(text)]
    return "`" * max(3, (max(runs) + 1) if runs else 3)


def _format_task_meta(
    hours: float | None,
    owner: str,
    depends_on: list[str],
    priority: str = "",
) -> str:
    parts: list[str] = []
    if hours is not None:
        parts.append(f"**Effort:** {hours:g}h")
    if owner:
        parts.append(f"**Owner:** @{owner}")
    if priority and priority != "medium":
        parts.append(f"**Priority:** {priority}")
    if depends_on:
        parts.append(f"**Depends on:** {', '.join(depends_on)}")
    return " · ".join(parts)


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
    project: str = "",
) -> str:
    """Produce structured Markdown purely from validated data objects."""
    title = _resolve_title(project, goal)
    goal_is_brief = _is_long_or_multiline_goal(goal)
    goal_summary = _summarize_goal(goal, title)

    task_count = len(created) if created else len(draft_tasks)
    effort_hours = (
        schedule.total_person_hours
        if schedule is not None
        else sum(
            (t.hours or 0.0) for t in (created if created else draft_tasks)
        )
    )
    subtitle = "Replan" if kept_done_ids else "Implementation plan"

    lines = [f"# {title}", "", f"_{subtitle}_", ""]

    if enhanced:
        lines += [f"**Status:** `{plan_status}`", ""]

    snapshot: list[str] = [f"**Tasks:** {task_count}"]
    if effort_hours > 0:
        snapshot.append(f"**Effort:** {effort_hours:g}h")
    if schedule is not None:
        snapshot.append(f"**Makespan:** {schedule.makespan_hours:g}h")
        snapshot.append(f"**Feasible:** {'yes' if schedule.feasible else 'NO'}")
    elif ctx is not None and ctx.total_person_hours is not None:
        snapshot.append(f"**Capacity:** {ctx.total_person_hours:g}h")
    lines += [" · ".join(snapshot), ""]

    if goal_summary:
        lines += [f"**Goal:** {goal_summary}", ""]
        if goal_is_brief:
            lines += ["_Full pasted project brief is preserved under **Source Brief** at the end._", ""]

    if design:
        lines += ["## Design", "", design.summary, ""]
        if design.components:
            lines.append("### Components")
            for c in design.components:
                deps = f" — depends on: {', '.join(c.dependencies)}" if c.dependencies else ""
                ev = f" `[refs: {', '.join(c.evidence_refs)}]`" if c.evidence_refs else ""
                note = f" _(assumption: {c.assumption_note})_" if c.assumption_note else ""
                lines.append(f"- **{c.name}:** {c.responsibility}{deps}{ev}{note}")
            lines.append("")
        for heading, items in (
            ("Interfaces", design.interfaces),
            ("Data", design.data),
            ("API Contracts", []),  # handled below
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

    lines += ["## Tasks", ""]
    if kept_done_ids:
        lines += [
            f"_Preserved {len(kept_done_ids)} done task(s): {', '.join(map(str, kept_done_ids))}._",
            "",
        ]
    if created:
        for t in created:
            lines.append(f"### {t.id}. {t.title}")
            meta_line = _format_task_meta(
                t.hours,
                t.owner or "",
                [str(d) for d in t.depends_on],
                getattr(t, "priority", "") or "",
            )
            if meta_line:
                lines.append(meta_line)
            if getattr(t, "description", ""):
                lines.append(t.description.strip())
            lines.append(f"- **Done when:** {t.acceptance}")
            if t.required_tests:
                lines.append(f"- **Tests:** {', '.join(t.required_tests)}")
            lines.append("")
    else:
        for td in draft_tasks:
            lines.append(f"### {td.key}. {td.title}")
            meta_line = _format_task_meta(
                td.hours,
                td.owner or "",
                list(td.depends_on),
                getattr(td, "priority", "") or "",
            )
            if meta_line:
                lines.append(meta_line)
            if getattr(td, "description", ""):
                lines.append(td.description.strip())
            lines.append(f"- **Done when:** {td.acceptance}")
            if getattr(td, "required_tests", None):
                lines.append(f"- **Tests:** {', '.join(td.required_tests)}")
            lines.append("")

    if schedule is not None:
        lines += [
            "## Schedule & Resource Allocation",
            "",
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
        lines.append("")

    if ctx is not None:
        lines += ["## Project Context Summary", ""]
        if ctx.team_members:
            members_txt = ", ".join(
                f"{m.id} ({m.name}: {m.available_hours:g}h)" for m in ctx.team_members
            )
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

    if warnings:
        lines += ["## Warnings", "", *[f"- {w}" for w in warnings], ""]

    if report is not None:
        lines += [
            "## Validation Report",
            "",
            f"- **Status:** `{report.status}` | **Errors:** {report.error_count} | **Warnings:** {report.warning_count}",
        ]
        for iss in report.issues:
            lines.append(f"- **[{iss.severity.upper()}] {iss.code}** ({iss.category}): {iss.message}")
        lines.append("")

    if revisions:
        lines += ["## Revision History", ""]
        for rv in revisions:
            status_txt = f"FAILED ({rv.error})" if rv.failed else f"{rv.status_before} -> {rv.status_after}"
            lines.append(f"- Attempt {rv.attempt}: {status_txt} (errors {rv.errors_before} -> {rv.errors_after})")
        lines.append("")

    if metrics is not None:
        lines += [
            "## Quality Metrics",
            "",
            f"- Constraint satisfaction: {metrics.constraint_satisfaction_rate:.0%}",
            f"- Requirement coverage: {metrics.requirement_coverage:.0%}",
            f"- Ownership coverage: {metrics.task_ownership_coverage:.0%}",
            f"- Evidence traceability: {metrics.evidence_traceability:.0%}",
            f"- Architecture-task consistency: {metrics.architecture_task_consistency:.0%}",
            f"- Acceptance criteria coverage: {metrics.acceptance_criteria_coverage:.0%}",
            f"- Deliverable coverage: {metrics.mandatory_deliverable_coverage:.0%}",
            f"- Deferred feature leakage: {metrics.deferred_feature_leakage}",
            "",
        ]

    if version_diff is not None:
        lines += ["## Changes Since Previous Plan", "", version_diff.summary, ""]

    if unresolved_issues:
        lines += ["## Unresolved Issues", "", *[f"- {u}" for u in unresolved_issues], ""]

    if goal_is_brief:
        raw_goal = goal.strip()
        fence = _fence_for(raw_goal)
        lines += ["## Source Brief", "", f"{fence}text", raw_goal, fence, ""]

    lines += [
        "---",
        f"_Run `{run_id}` · model `{answered_by}` · tokens `{tokens}` · {seconds:.0f}s_",
    ]
    return "\n".join(lines) + "\n"
