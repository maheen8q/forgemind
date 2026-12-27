"""test_before -> propose -> try_fix, with at most one retry. Never applies edits."""

import logging
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ..nodes import ask
from . import fix
from .sandbox import TestRun

log = logging.getLogger("forgemind")


class FixState(TypedDict):
    root: str
    output: str
    attempt: int
    stop: bool
    before: TestRun | None
    draft: fix.FixDraft | None
    changes: dict[str, tuple[str, str, str]] | None
    proposal: fix.Proposal | None


def initial_state(root: Path) -> FixState:
    return {
        "root": str(root.resolve()),
        "output": "",
        "attempt": 0,
        "stop": False,
        "before": None,
        "draft": None,
        "changes": None,
        "proposal": None,
    }


def build_fix_graph(model, run_tests):
    """Build a graph that proposes and tests a fix on a copy, never editing the project."""

    def test_before(state: FixState):
        log.info("run tests")
        before = run_tests(Path(state["root"]))
        return {"before": before, "output": before.output}

    def propose(state: FixState):
        attempt = state["attempt"] + 1
        log.info("diagnose" if attempt == 1 else "that fix failed the tests; try once more")
        root = Path(state["root"])
        try:
            draft = ask(model, fix.FixDraft, fix.PROMPT, fix.material(root, state["output"]))
            changes = fix.patched(root, draft.edits)
        except ValueError:
            if state["proposal"] is None:
                raise
            # The retry was unusable: keep the tested attempt.
            return {"attempt": attempt, "draft": None, "changes": None, "stop": True}
        return {"attempt": attempt, "draft": draft, "changes": changes, "stop": False}

    def try_fix(state: FixState):
        root = Path(state["root"])
        proposal = fix._try(root, state["draft"], state["changes"], state["before"], run_tests)
        output = state["output"]
        if not proposal.after.passed:
            output = (
                f"{state['before'].output}\n\nA previous fix was tried and the tests still failed.\n"
                f"Rejected diff:\n{proposal.diff}\nTest output with it:\n"
                f"{proposal.after.output}\n\nWrite your edits against the original files below."
            )
        return {"proposal": proposal, "output": output, "draft": None, "changes": None}

    def after_test(state: FixState) -> str:
        return END if state["before"].passed else "propose"

    def after_propose(state: FixState) -> str:
        return END if state["stop"] else "try_fix"

    def after_try(state: FixState) -> str:
        if state["proposal"].after.passed or state["attempt"] >= fix.MAX_ATTEMPTS:
            return END
        return "propose"

    builder = StateGraph(FixState)
    builder.add_node("test_before", test_before)
    builder.add_node("propose", propose)
    builder.add_node("try_fix", try_fix)
    builder.add_edge(START, "test_before")
    builder.add_conditional_edges("test_before", after_test, ["propose", END])
    builder.add_conditional_edges("propose", after_propose, ["try_fix", END])
    builder.add_conditional_edges("try_fix", after_try, ["propose", END])
    return builder.compile()
