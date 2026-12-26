"""Shared graph state. Lists marked with `add` are append-only."""

from operator import add
from typing import Annotated, TypedDict

from .schemas import Critique, ProblemDefinition, Report, Response, Review, TeamContext


class ForgeState(TypedDict):
    proposal: str
    context: str
    team: TeamContext
    problem: ProblemDefinition | None
    reviews: Annotated[list[Review], add]  # every round is kept
    responses: Annotated[list[Response], add]
    critiques: Annotated[list[Critique], add]
    report: Report | None
