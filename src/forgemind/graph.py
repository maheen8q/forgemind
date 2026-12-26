"""Wiring only. Decisions live in logic.py, work lives in nodes.py."""

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from . import logic, nodes
from .schemas import ROLES
from .state import ForgeState


def route_after_critic(state):
    critiques = state["critiques"]
    if not logic.should_revise(critiques):
        return "synthesize"
    latest = logic.latest_reviews(state["reviews"])
    challenged = {}
    for c in logic.open_blocking(critiques):
        challenged.setdefault(c.target, []).append(c)
    # One Send per challenged reviewer; all of them run in parallel.
    return [
        Send(
            "revise",
            {
                "review": latest[role],
                "challenges": mine,
                "history": state["reviews"],
                "proposal": state["proposal"],
                "context": state["context"],
                "team": state["team"],
                "problem": state["problem"],
            },
        )
        for role, mine in challenged.items()
    ]


def build_graph(model, critic: bool = True, critic_model=None):
    builder = StateGraph(ForgeState)
    builder.add_node("intake", nodes.make_intake(model))
    builder.add_node("synthesize", nodes.make_synthesize(model))
    for role in ROLES:
        builder.add_node(role, nodes.make_reviewer(model, role))
        builder.add_edge("intake", role)  # fan out
    builder.add_edge(START, "intake")

    if critic:
        builder.add_node("critic", nodes.make_critic(critic_model or model))
        builder.add_node("revise", nodes.make_revise(model))
        builder.add_edge(list(ROLES), "critic")  # fan in: wait for all three
        builder.add_conditional_edges("critic", route_after_critic, ["revise", "synthesize"])
        builder.add_edge("revise", "critic")
    else:
        builder.add_edge(list(ROLES), "synthesize")

    builder.add_edge("synthesize", END)
    return builder.compile()


def initial_state(proposal, team, context=""):
    return {
        "proposal": proposal,
        "context": context,
        "team": team,
        "problem": None,
        "reviews": [],
        "responses": [],
        "critiques": [],
        "report": None,
    }
