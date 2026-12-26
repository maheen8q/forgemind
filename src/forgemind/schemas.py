"""Data shapes. *Draft models are what the LLM returns; code adds IDs and rounds."""

from typing import Literal

from pydantic import BaseModel, Field

Role = Literal["technical", "feasibility", "product"]
ROLES: tuple[Role, ...] = ("technical", "feasibility", "product")

Basis = Literal["from_input", "model_knowledge", "inference"]
Severity = Literal["blocker", "major", "minor"]
Verdict = Literal["proceed", "reduce_scope", "pivot", "reject"]


class TeamContext(BaseModel):
    members: int = Field(ge=1)
    productive_hours_per_person: float = Field(gt=0)
    skills: list[str] = []


class CapacityClaim(BaseModel):
    """Inputs only. Code does the arithmetic."""

    what: str
    workers: int = Field(ge=1, description="Things that work in parallel")
    minutes_per_job: float = Field(gt=0)
    window_minutes: float = Field(gt=0, description="Time available")
    demand: int = Field(ge=0, description="Jobs that must finish in the window")


class ProblemDefinition(BaseModel):
    statement: str
    requirements: list[str]
    constraints: list[str]
    assumptions: list[str]
    unknowns: list[str]
    success_criteria: list[str]
    capacity_claims: list[CapacityClaim] = []


class FindingDraft(BaseModel):
    title: str
    severity: Severity
    claim: str
    reasoning: str
    basis: Basis
    quote: str | None = Field(None, description="Exact text copied from the proposal")
    action: str


class Evidence(BaseModel):
    """Built by code only, never by the model."""

    kind: Literal["proposal_quote", "computation"]
    detail: str
    verified: bool  # True only if code checked it


class Finding(FindingDraft):
    id: str
    evidence: list[Evidence] = []


class ReviewDraft(BaseModel):
    findings: list[FindingDraft]


class Review(BaseModel):
    role: Role
    round: int
    status: Literal["ok", "failed"]
    findings: list[Finding] = []
    error: str | None = None


class ChallengeDraft(BaseModel):
    target: Role
    finding_id: str | None = Field(None, description="Null means something is missing")
    kind: Literal["unsupported", "contradiction", "math", "missing", "feasibility"]
    question: str
    blocking: bool


class Challenge(ChallengeDraft):
    id: str


class Resolution(BaseModel):
    challenge_id: str
    resolved: bool
    reason: str


class CritiqueDraft(BaseModel):
    resolutions: list[Resolution] = []
    challenges: list[ChallengeDraft] = []


class Critique(BaseModel):
    resolutions: list[Resolution] = []
    new_challenges: list[Challenge] = []
    failed: bool = False
    reviews_seen: int = 0  # length of the review list the critic looked at


class Response(BaseModel):
    challenge_id: str
    action: Literal["revise", "withdraw", "defend"]
    explanation: str
    new_finding: FindingDraft | None = None


class RevisionDraft(BaseModel):
    responses: list[Response]


class SynthesisDraft(BaseModel):
    verdict: Verdict
    summary: str
    top_risks: list[str] = Field(description="Finding IDs, most important first")
    changes: list[str]


class Report(SynthesisDraft):
    unresolved: list[str] = []
    failed_reviews: list[str] = []
    review_note: str = ""


class BaselineDraft(BaseModel):
    """Single-agent comparison: one call does everything."""

    findings: list[FindingDraft]
    verdict: Verdict
    summary: str
    changes: list[str]
