"""Structured LangGraph planning workflow:
design -> tasks -> check (schedule + deterministic validate) -> [revise -> check]*
"""

from __future__ import annotations

import logging
import time
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ..nodes import QuotaExhausted, ask
from .plan_validator import (
    build_revision_feedback,
    compute_plan_metrics,
    validate_plan,
)
from .planning_schemas import (
    PlanMetrics,
    PlanningContext,
    PlanStatus,
    RevisionAttempt,
    ScheduleResult,
    StageExecutionMeta,
    ValidationReport,
)
from .scheduler import schedule_tasks
from .tasks import (
    DESIGN_PROMPT,
    PROMPT,
    REVISE_PLAN_PROMPT,
    DesignDraft,
    PlanDraft,
    TaskDraft,
    capacity_warnings,
    constraint_warnings,
    order,
)

log = logging.getLogger("forgemind")


class PlanState(TypedDict):
    goal: str
    notes: str
    constraints: str
    required_constraints: list[str]
    capacity_hours: float | None
    elapsed_hours: float | None
    reserve_hours: float | None
    existing_done: list[str]
    planning_context: PlanningContext | None
    strict_validation: bool
    max_revisions: int
    design: DesignDraft | None
    draft_tasks: list[TaskDraft]
    ordered_tasks: list[TaskDraft]
    total_hours: float
    warnings: list[str]
    schedule: ScheduleResult | None
    validation_report: ValidationReport | None
    plan_status: PlanStatus
    metrics: PlanMetrics | None
    initial_plan: dict | None
    revision_attempts: list[RevisionAttempt]
    revision_feedback: str
    revision_count: int
    unresolved_issues: list[str]
    stage_metadata: list[StageExecutionMeta]
    error_codes: list[str]


def initial_state(
    goal: str,
    notes: str = "",
    capacity_hours: float | None = None,
    existing_done: list[str] | None = None,
    *,
    constraints: str = "",
    required_constraints: list[str] | None = None,
    planning_context: PlanningContext | None = None,
    elapsed_hours: float | None = None,
    reserve_hours: float | None = None,
    strict_validation: bool = False,
    max_revisions: int = 0,
) -> PlanState:
    return {
        "goal": goal,
        "notes": notes,
        "constraints": constraints,
        "required_constraints": list(required_constraints or []),
        "capacity_hours": capacity_hours,
        "elapsed_hours": elapsed_hours,
        "reserve_hours": reserve_hours,
        "existing_done": list(existing_done or []),
        "planning_context": planning_context,
        "strict_validation": strict_validation,
        "max_revisions": max(0, int(max_revisions)),
        "design": None,
        "draft_tasks": [],
        "ordered_tasks": [],
        "total_hours": 0.0,
        "warnings": [],
        "schedule": None,
        "validation_report": None,
        "plan_status": "valid",
        "metrics": None,
        "initial_plan": None,
        "revision_attempts": [],
        "revision_feedback": "",
        "revision_count": 0,
        "unresolved_issues": [],
        "stage_metadata": [],
        "error_codes": [],
    }


def _tag(name: str, text: str) -> str:
    safe = text
    for t in ("goal", "notes", "constraints", "context", "design", "done", "draft_tasks", "validation_feedback"):
        safe = safe.replace(f"<{t}", f"< {t}").replace(f"</{t}", f"< /{t}")
    return f"<{name}>\n{safe}\n</{name}>"


def _format_context_block(ctx: PlanningContext | None) -> str:
    if ctx is None:
        return ""
    parts = [f"Project: {ctx.project}"]
    if ctx.team_members:
        parts.append("Team members:")
        for m in ctx.team_members:
            sk = f" (skills: {', '.join(m.skills)})" if m.skills else " (skills: unknown)"
            parts.append(f"- {m.id} ({m.name}): {m.available_hours:g}h available{sk}")
    if ctx.total_person_hours is not None:
        parts.append(f"Total person-hours: {ctx.total_person_hours:g}h")
    if ctx.reserve_hours is not None:
        usable = (
            round(max(0.0, ctx.total_person_hours - ctx.reserve_hours), 2)
            if ctx.total_person_hours is not None else None
        )
        parts.append(
            f"Contingency reserve (keep unallocated): {ctx.reserve_hours:g}h"
            + (f" (usable implementation capacity: {usable:g}h)" if usable is not None else "")
        )
    if ctx.elapsed_hours is not None:
        parts.append(f"Elapsed hackathon window: {ctx.elapsed_hours:g}h")
    if ctx.absolute_deadline:
        parts.append(f"Deadline: {ctx.absolute_deadline}")
    if ctx.paid_services_prohibited:
        parts.append("Budget restriction: Paid APIs and paid cloud services are PROHIBITED.")
    if ctx.scope_items:
        parts.append("Feature/requirement scope registry:")
        for si in ctx.scope_items:
            cond = f" (unblock condition: {si.resolution_condition})" if si.resolution_condition else ""
            parts.append(f"- {si.id} [{si.status}]: {si.title}{cond}")
    if ctx.rules:
        parts.append("Rules with assessment state:")
        for r in ctx.rules:
            flag = " [disqualifying]" if r.disqualifying else ""
            parts.append(f"- {r.id}{flag} ({r.status}): {r.text}")
    if ctx.conflicts:
        parts.append("Upstream conflicts (must address explicitly):")
        for cf in ctx.conflicts:
            parts.append(f"- {cf.id}: {cf.description}")
    if ctx.uncertainties:
        parts.append("Preserved uncertainties:")
        for u in ctx.uncertainties[:12]:
            parts.append(f"- {u}")
    return "\n".join(parts)


def _is_enhanced(state: PlanState) -> bool:
    return (
        state["planning_context"] is not None
        or state["strict_validation"]
        or state["max_revisions"] > 0
        or state["elapsed_hours"] is not None
        or state["reserve_hours"] is not None
    )


def build_plan_graph(model):
    """Build the Planning LangGraph.

    In legacy mode (no planning_context, strict_validation=False, max_revisions=0),
    runs exact `design -> tasks -> check` for full backward compatibility.
    In enhanced mode, runs scheduling, full deterministic validation, metrics, and
    bounded revision (`check -> revise -> check` up to `max_revisions`).
    """

    def design(state: PlanState):
        log.info("design")
        t0 = time.monotonic()
        parts = [_tag("goal", state["goal"]), _tag("notes", state["notes"])]
        ctx_block = _format_context_block(state["planning_context"])
        if ctx_block:
            parts.append(_tag("context", ctx_block))
        if state["constraints"].strip():
            parts.append(_tag("constraints", state["constraints"]))
        if state["existing_done"]:
            parts.append(_tag("done", "\n".join(f"- {t}" for t in state["existing_done"])))
        if state["capacity_hours"] is not None:
            parts.append(f"Team capacity: {state['capacity_hours']:g} person-hours.")
        draft = ask(model, DesignDraft, DESIGN_PROMPT, "\n".join(parts))
        ms = int((time.monotonic() - t0) * 1000)
        meta = list(state["stage_metadata"]) + [
            StageExecutionMeta(stage="design", duration_ms=ms, status="ok")
        ]
        return {"design": draft, "stage_metadata": meta}

    def tasks(state: PlanState):
        log.info("tasks")
        t0 = time.monotonic()
        design_json = state["design"].model_dump_json(indent=1) if state["design"] else "{}"
        parts = [
            _tag("goal", state["goal"]),
            _tag("notes", state["notes"]),
        ]
        ctx_block = _format_context_block(state["planning_context"])
        if ctx_block:
            parts.append(_tag("context", ctx_block))
        if state["constraints"].strip():
            parts.append(_tag("constraints", state["constraints"]))
        parts.append(_tag("design", design_json))
        if state["existing_done"]:
            parts.append(_tag("done", "\n".join(f"- {t}" for t in state["existing_done"])))
        if state["capacity_hours"] is not None:
            parts.append(f"Team capacity: {state['capacity_hours']:g} person-hours.")
        draft = ask(model, PlanDraft, PROMPT, "\n".join(parts))
        ms = int((time.monotonic() - t0) * 1000)
        meta = list(state["stage_metadata"]) + [
            StageExecutionMeta(stage="tasks", duration_ms=ms, status="ok")
        ]
        return {"draft_tasks": draft.tasks, "stage_metadata": meta}

    def check(state: PlanState):
        log.info("check plan")
        t0 = time.monotonic()
        enhanced = _is_enhanced(state)
        raw_tasks = state["draft_tasks"]
        meta = list(state["stage_metadata"])
        error_codes = list(state["error_codes"])

        # Order tasks if acyclic; in enhanced mode, preserve invalid draft for validation report!
        ordered: list[TaskDraft]
        if enhanced:
            try:
                ordered = order(raw_tasks)
            except ValueError:
                ordered = list(raw_tasks)
        else:
            ordered = order(raw_tasks)

        total = round(sum(t.hours for t in ordered if t.hours is not None), 2)

        if not enhanced:
            warnings = capacity_warnings(ordered, state["capacity_hours"])
            warnings.extend(constraint_warnings(state["design"], state["required_constraints"]))
            return {
                "ordered_tasks": ordered,
                "total_hours": total,
                "warnings": warnings,
                "plan_status": "partially_valid" if warnings else "valid",
            }

        sched = schedule_tasks(
            ordered,
            state["planning_context"],
            capacity_hours=state["capacity_hours"],
            elapsed_limit_hours=state["elapsed_hours"],
            reserve_hours=state["reserve_hours"],
        )
        report = validate_plan(
            ctx=state["planning_context"],
            design=state["design"],
            tasks=ordered,
            schedule=sched,
            strict=state["strict_validation"] or state["planning_context"] is not None,
        )

        # Preserve initial plan snapshot before any revision.
        init_plan = state["initial_plan"]
        if init_plan is None:
            init_plan = {
                "design": state["design"].model_dump() if state["design"] else None,
                "tasks": [t.model_dump() for t in ordered],
                "total_hours": total,
                "status": report.status,
                "error_count": report.error_count,
                "warning_count": report.warning_count,
            }

        # Update last revision attempt's post-revision status if we just came from revise.
        attempts = list(state["revision_attempts"])
        if attempts and state["revision_count"] == len(attempts) and not attempts[-1].failed:
            last = attempts[-1].model_copy(update={
                "status_after": report.status,
                "errors_after": report.error_count,
                "warnings_after": report.warning_count,
            })
            attempts[-1] = last

        rev_succeeded: bool | None = None
        if attempts:
            rev_succeeded = report.passed

        metrics = compute_plan_metrics(
            ctx=state["planning_context"],
            design=state["design"],
            tasks=ordered,
            schedule=sched,
            report=report,
            revision_count=state["revision_count"],
            revision_succeeded=rev_succeeded,
        )

        warnings = [
            f"{'ERROR' if i.severity == 'error' else 'WARNING'} [{i.code}]: {i.message}"
            for i in report.issues
            if i.severity in ("error", "warning")
        ]
        # Keep constraint_warnings compatibility when required_constraints supplied without ctx.
        if state["planning_context"] is None and state["required_constraints"]:
            for w in constraint_warnings(state["design"], state["required_constraints"]):
                if w not in warnings:
                    warnings.append(w)

        unresolved = [
            f"[{i.code}] {i.message}" for i in report.issues if i.severity == "error"
        ]
        for i in report.issues:
            if i.severity == "error" and i.code not in error_codes:
                error_codes.append(i.code)

        ms = int((time.monotonic() - t0) * 1000)
        meta.append(StageExecutionMeta(
            stage="check",
            duration_ms=ms,
            status="ok" if report.passed else "failed",
            detail=f"status={report.status}, errors={report.error_count}, warnings={report.warning_count}",
        ))
        feedback = build_revision_feedback(report, sched) if not report.passed else ""

        return {
            "ordered_tasks": ordered,
            "total_hours": total,
            "warnings": warnings,
            "schedule": sched,
            "validation_report": report,
            "plan_status": report.status,
            "metrics": metrics,
            "initial_plan": init_plan,
            "revision_attempts": attempts,
            "revision_feedback": feedback,
            "unresolved_issues": unresolved,
            "stage_metadata": meta,
            "error_codes": error_codes,
        }

    def revise(state: PlanState):
        attempt_no = state["revision_count"] + 1
        log.info("revise plan (attempt %d/%d)", attempt_no, state["max_revisions"])
        t0 = time.monotonic()
        report = state["validation_report"]
        status_before: PlanStatus = report.status if report else "invalid"
        errors_before = report.error_count if report else 0

        design_json = state["design"].model_dump_json(indent=1) if state["design"] else "{}"
        draft_json = PlanDraft(tasks=state["ordered_tasks"]).model_dump_json(indent=1)
        parts = [
            _tag("goal", state["goal"]),
            _tag("design", design_json),
            _tag("draft_tasks", draft_json),
            _tag("validation_feedback", state["revision_feedback"]),
        ]
        ctx_block = _format_context_block(state["planning_context"])
        if ctx_block:
            parts.append(_tag("context", ctx_block))
        if state["constraints"].strip():
            parts.append(_tag("constraints", state["constraints"]))
        if state["existing_done"]:
            parts.append(_tag("done", "\n".join(f"- {t}" for t in state["existing_done"])))

        attempts = list(state["revision_attempts"])
        meta = list(state["stage_metadata"])
        error_codes = list(state["error_codes"])
        try:
            revised = ask(model, PlanDraft, REVISE_PLAN_PROMPT, "\n".join(parts))
            ms = int((time.monotonic() - t0) * 1000)
            attempts.append(RevisionAttempt(
                attempt=attempt_no,
                feedback=state["revision_feedback"],
                status_before=status_before,
                status_after=status_before,
                errors_before=errors_before,
                errors_after=errors_before,
                warnings_after=report.warning_count if report else 0,
            ))
            meta.append(StageExecutionMeta(
                stage=f"revise#{attempt_no}", duration_ms=ms, status="ok"
            ))
            return {
                "draft_tasks": revised.tasks,
                "revision_count": attempt_no,
                "revision_attempts": attempts,
                "stage_metadata": meta,
            }
        except QuotaExhausted:
            raise
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            err_txt = str(exc)[:300]
            log.warning("plan revision %d failed: %s", attempt_no, err_txt)
            if "REVISION_PROVIDER_ERROR" not in error_codes:
                error_codes.append("REVISION_PROVIDER_ERROR")
            attempts.append(RevisionAttempt(
                attempt=attempt_no,
                feedback=state["revision_feedback"],
                status_before=status_before,
                status_after=status_before,
                errors_before=errors_before,
                errors_after=errors_before,
                warnings_after=report.warning_count if report else 0,
                failed=True,
                error=err_txt,
            ))
            meta.append(StageExecutionMeta(
                stage=f"revise#{attempt_no}",
                duration_ms=ms,
                status="failed",
                error_code="REVISION_PROVIDER_ERROR",
                detail=err_txt,
            ))
            return {
                "revision_count": state["max_revisions"],  # stop looping on provider error
                "revision_attempts": attempts,
                "stage_metadata": meta,
                "error_codes": error_codes,
            }

    def route_after_check(state: PlanState):
        if not _is_enhanced(state):
            return END
        report = state["validation_report"]
        if report is None or report.passed:
            return END
        if state["revision_count"] < state["max_revisions"]:
            return "revise"
        return END

    builder = StateGraph(PlanState)
    builder.add_node("design", design)
    builder.add_node("tasks", tasks)
    builder.add_node("check", check)
    builder.add_node("revise", revise)
    builder.add_edge(START, "design")
    builder.add_edge("design", "tasks")
    builder.add_edge("tasks", "check")
    builder.add_conditional_edges("check", route_after_check, {"revise": "revise", END: END})
    builder.add_edge("revise", "check")
    return builder.compile()
