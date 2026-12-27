"""design -> tasks -> check (deterministic ordering and capacity checks)."""

import logging
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ..nodes import ask
from .tasks import (
    DESIGN_PROMPT,
    PROMPT,
    DesignDraft,
    PlanDraft,
    TaskDraft,
    capacity_warnings,
    order,
)

log = logging.getLogger("forgemind")


class PlanState(TypedDict):
    goal: str
    notes: str
    capacity_hours: float | None
    existing_done: list[str]
    design: DesignDraft | None
    draft_tasks: list[TaskDraft]
    ordered_tasks: list[TaskDraft]
    total_hours: float
    warnings: list[str]


def initial_state(goal: str, notes: str = "", capacity_hours: float | None = None,
                  existing_done: list[str] | None = None) -> PlanState:
    return {
        "goal": goal,
        "notes": notes,
        "capacity_hours": capacity_hours,
        "existing_done": list(existing_done or []),
        "design": None,
        "draft_tasks": [],
        "ordered_tasks": [],
        "total_hours": 0.0,
        "warnings": [],
    }


def _tag(name: str, text: str) -> str:
    safe = text
    for t in ("goal", "notes", "design", "done"):
        safe = safe.replace(f"<{t}", f"< {t}").replace(f"</{t}", f"< /{t}")
    return f"<{name}>\n{safe}\n</{name}>"


def build_plan_graph(model):
    """Build a planning graph: design -> tasks -> code checks (never writes to DB)."""

    def design(state: PlanState):
        log.info("design")
        parts = [_tag("goal", state["goal"]), _tag("notes", state["notes"])]
        if state["existing_done"]:
            parts.append(_tag("done", "\n".join(f"- {t}" for t in state["existing_done"])))
        draft = ask(model, DesignDraft, DESIGN_PROMPT, "\n".join(parts))
        return {"design": draft}

    def tasks(state: PlanState):
        log.info("tasks")
        design_json = state["design"].model_dump_json(indent=1) if state["design"] else "{}"
        parts = [
            _tag("goal", state["goal"]),
            _tag("notes", state["notes"]),
            _tag("design", design_json),
        ]
        if state["existing_done"]:
            parts.append(_tag("done", "\n".join(f"- {t}" for t in state["existing_done"])))
        if state["capacity_hours"] is not None:
            parts.append(f"Team capacity: {state['capacity_hours']:g} person-hours.")
        draft = ask(model, PlanDraft, PROMPT, "\n".join(parts))
        return {"draft_tasks": draft.tasks}

    def check(state: PlanState):
        log.info("check plan")
        ordered = order(state["draft_tasks"])
        total = round(sum(t.hours for t in ordered if t.hours is not None), 2)
        warnings = capacity_warnings(ordered, state["capacity_hours"])
        return {"ordered_tasks": ordered, "total_hours": total, "warnings": warnings}

    builder = StateGraph(PlanState)
    builder.add_node("design", design)
    builder.add_node("tasks", tasks)
    builder.add_node("check", check)
    builder.add_edge(START, "design")
    builder.add_edge("design", "tasks")
    builder.add_edge("tasks", "check")
    builder.add_edge("check", END)
    return builder.compile()
