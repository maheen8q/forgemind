"""Small LangGraph orchestration view: inspect -> apply_feedback -> suggest.

Never calls an LLM and never executes child workflows automatically.
The user chooses which stage to run next.
"""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ..core.evidence import EvidenceItem, extract_evidence
from ..core.runs import RunStore
from . import rules
from .schemas import AttachedRun, Session, SessionView, Suggestion
from .store import SessionStore


class SessionState(TypedDict):
    session: Session
    attached: list[AttachedRun]
    run_rows: dict[str, dict]
    runs: list[AttachedRun]
    evidence: list[EvidenceItem]
    suggestions: list[Suggestion]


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
        return {"runs": evaluated, "evidence": evidence}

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
    )


def prepare_stage_inputs(stage: str, raw_inputs: dict, session_id: str,
                         session_store: SessionStore,
                         run_store: RunStore) -> tuple[dict, list[str]]:
    """Inject upstream session context and return (inputs, input_run_ids)."""
    view = load_session_view(session_id, session_store, run_store)
    if view is None:
        raise ValueError(f"no such session {session_id}")
    rows = {}
    for item in view.runs:
        row = run_store.get(item.run_id)
        if row is not None:
            rows[item.run_id] = row
    extra, used_ids = rules.child_context(stage, view.runs, rows)
    inputs = dict(raw_inputs)
    inputs.setdefault("project", view.session.project)
    if stage in ("scrutiny", "research") and extra:
        existing = str(inputs.get("context") or "").strip()
        inputs["context"] = f"{existing}\n\n{extra}".strip() if existing else extra
    elif stage == "plan" and extra:
        existing = str(inputs.get("goal") or "").strip()
        inputs["goal"] = f"{existing}\n\n{extra}".strip() if existing else extra
    elif stage == "repository":
        q_parts: list[str] = []
        existing = str(inputs.get("question") or "").strip()
        if existing:
            q_parts.append(existing)
        idea_txt = view.session.idea.strip()
        if idea_txt and idea_txt not in existing:
            q_parts.append(f"Session idea: {idea_txt}")
        if extra:
            q_parts.append(extra)
        if q_parts:
            inputs["question"] = "\n\n".join(q_parts)
    return inputs, used_ids
