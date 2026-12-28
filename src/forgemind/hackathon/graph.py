"""Small LangGraph orchestration view: inspect -> apply_feedback -> suggest.

Never calls an LLM and never executes child workflows automatically.
The user chooses which stage to run next.
"""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ..core.evidence import EvidenceItem, extract_evidence
from ..core.runs import RunStore
from ..execution.planning_context import normalize_planning_context
from . import rules
from .schemas import AttachedRun, ScrutinyBlocker, Session, SessionView, Suggestion
from .store import SessionStore


class SessionState(TypedDict):
    session: Session
    attached: list[AttachedRun]
    run_rows: dict[str, dict]
    runs: list[AttachedRun]
    evidence: list[EvidenceItem]
    suggestions: list[Suggestion]
    scrutiny_blockers: list[ScrutinyBlocker]


def build_session_graph(session_store: SessionStore, run_store: RunStore):
    def inspect(state: SessionState):
        attached = session_store.runs(state["session"].id)
        rows = {}
        for item in attached:
            row = run_store.get(item.run_id)
            if row is not None:
                rows[item.run_id] = row
        return {"attached": attached, "run_rows": rows}

    def apply_feedback(state: SessionState):
        evaluated = rules.evaluate_runs(state["attached"], state["run_rows"])
        evidence: list[EvidenceItem] = []
        for item in evaluated:
            if item.status == "succeeded" and not item.superseded:
                row = state["run_rows"].get(item.run_id)
                if row is not None:
                    evidence.extend(extract_evidence(row))
        blockers = rules.scrutiny_blocker_items(evaluated, state["run_rows"])
        return {"runs": evaluated, "evidence": evidence, "scrutiny_blockers": blockers}

    def suggest(state: SessionState):
        return {"suggestions": rules.suggest_next_steps(state["runs"], state["run_rows"])}

    builder = StateGraph(SessionState)
    builder.add_node("inspect", inspect)
    builder.add_node("apply_feedback", apply_feedback)
    builder.add_node("suggest", suggest)
    builder.add_edge(START, "inspect")
    builder.add_edge("inspect", "apply_feedback")
    builder.add_edge("apply_feedback", "suggest")
    builder.add_edge("suggest", END)
    return builder.compile()


def load_session_view(session_id: str, session_store: SessionStore,
                      run_store: RunStore) -> SessionView | None:
    session = session_store.get(session_id)
    if session is None:
        return None
    initial: SessionState = {
        "session": session,
        "attached": [],
        "run_rows": {},
        "runs": [],
        "evidence": [],
        "suggestions": [],
        "scrutiny_blockers": [],
    }
    final = build_session_graph(session_store, run_store).invoke(initial)
    runs = final["runs"]
    return SessionView(
        session=session,
        runs=runs,
        latest_by_stage=rules.latest_by_stage(runs),
        stale_runs=[r for r in runs if r.stale],
        suggestions=final["suggestions"],
        evidence=final["evidence"],
        scrutiny_blockers=final["scrutiny_blockers"],
    )


def prepare_stage_inputs(stage: str, raw_inputs: dict, session_id: str,
                         session_store: SessionStore,
                         run_store: RunStore) -> tuple[dict, list[str]]:
    """Apply session profile defaults, inject upstream context, and return (inputs, input_run_ids)."""
    view = load_session_view(session_id, session_store, run_store)
    if view is None:
        raise ValueError(f"no such session {session_id}")
    session = view.session
    rows = {}
    for item in view.runs:
        row = run_store.get(item.run_id)
        if row is not None:
            rows[item.run_id] = row
    extra, used_ids = rules.child_context(stage, view.runs, rows)
    inputs = dict(raw_inputs)
    inputs.setdefault("project", session.project)
    idea_txt = session.idea.strip()
    deadline_txt = session.deadline.strip()
    deadline_line = f"Session deadline: {deadline_txt}" if deadline_txt else ""

    if stage == "scrutiny":
        if not str(inputs.get("proposal") or "").strip() and idea_txt:
            inputs["proposal"] = idea_txt
        if inputs.get("members") is None and session.members is not None:
            inputs["members"] = session.members
        if inputs.get("hours") is None and session.hours is not None:
            inputs["hours"] = session.hours
        ctx_parts: list[str] = []
        existing = str(inputs.get("context") or "").strip()
        if existing:
            ctx_parts.append(existing)
        if deadline_line and deadline_line not in existing:
            ctx_parts.append(deadline_line)
        if extra:
            ctx_parts.append(extra)
        if ctx_parts:
            inputs["context"] = "\n\n".join(ctx_parts)
    elif stage == "research":
        if extra:
            existing = str(inputs.get("context") or "").strip()
            inputs["context"] = f"{existing}\n\n{extra}".strip() if existing else extra
    elif stage == "plan":
        existing = str(inputs.get("goal") or "").strip() or idea_txt
        goal_parts: list[str] = []
        if existing:
            goal_parts.append(existing)
        if deadline_line and deadline_line not in existing:
            goal_parts.append(deadline_line)
        if goal_parts:
            inputs["goal"] = "\n\n".join(goal_parts)
        c_parts: list[str] = []
        existing_constraints = str(inputs.get("constraints") or "").strip()
        if existing_constraints:
            c_parts.append(existing_constraints)
        if extra:
            c_parts.append(extra)
        if c_parts:
            inputs["constraints"] = "\n\n".join(c_parts)
        if used_ids:
            inputs["upstream_run_ids"] = used_ids
        req_constraints = rules.required_plan_constraints(view.runs, rows)
        if req_constraints:
            inputs["required_constraints"] = req_constraints
        if (inputs.get("capacity_hours") is None
                and session.members is not None and session.hours is not None):
            inputs["capacity_hours"] = session.members * session.hours
        if inputs.get("planning_context") is None:
            pctx = normalize_planning_context(
                project=session.project,
                goal=str(inputs.get("goal") or ""),
                runs=view.runs,
                run_rows=rows,
                members_count=session.members,
                hours_per_person=session.hours,
                elapsed_hours=inputs.get("elapsed_hours"),
                reserve_hours=inputs.get("reserve_hours"),
                deadline=deadline_txt,
                raw_constraints_text=str(inputs.get("constraints") or ""),
            )
            inputs["planning_context"] = pctx.model_dump(mode="json")
        inputs.setdefault("max_revisions", 2)
    elif stage == "repository":
        if not str(inputs.get("target") or "").strip() and session.repo_url.strip():
            inputs["target"] = session.repo_url.strip()
        q_parts: list[str] = []
        existing = str(inputs.get("question") or "").strip()
        if existing:
            q_parts.append(existing)
        if idea_txt and idea_txt not in existing:
            q_parts.append(f"Session idea: {idea_txt}")
        if extra:
            q_parts.append(extra)
        if q_parts:
            inputs["question"] = "\n\n".join(q_parts)
    return inputs, used_ids
