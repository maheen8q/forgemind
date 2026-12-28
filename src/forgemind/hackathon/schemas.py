"""Typed contracts for hackathon session orchestration."""

from typing import Literal

from pydantic import BaseModel, Field

from ..core.evidence import EvidenceItem

StageName = Literal["rulebook", "research", "scrutiny", "repository", "plan", "fix"]
STAGES: tuple[StageName, ...] = (
    "rulebook", "research", "scrutiny", "repository", "plan", "fix",
)


class Session(BaseModel):
    id: str
    name: str
    project: str
    idea: str = ""
    members: int | None = None
    hours: float | None = None
    deadline: str = ""
    repo_url: str = ""
    created_at: str


class AttachedRun(BaseModel):
    seq: int
    session_id: str
    stage: StageName
    run_id: str
    input_run_ids: list[str] = Field(default_factory=list)
    attached_at: str
    # Live status and stale flags are derived from RunStore + chronological order.
    status: str = "queued"
    summary: str | None = None
    error: str | None = None
    stale: bool = False
    stale_reason: str | None = None
    superseded: bool = False


class Suggestion(BaseModel):
    stage: StageName
    reason: str
    based_on_run_ids: list[str] = Field(default_factory=list)


class ScrutinyBlocker(BaseModel):
    run_id: str
    title: str
    severity: str
    claim: str = ""
    action: str = ""


class SessionView(BaseModel):
    session: Session
    runs: list[AttachedRun] = Field(default_factory=list)
    latest_by_stage: dict[str, AttachedRun] = Field(default_factory=dict)
    stale_runs: list[AttachedRun] = Field(default_factory=list)
    suggestions: list[Suggestion] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    scrutiny_blockers: list[ScrutinyBlocker] = Field(default_factory=list)
