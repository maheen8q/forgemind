"""*Draft models come from the LLM. Everything else is built by code."""

from typing import Literal

from pydantic import BaseModel, Field

QueryKind = Literal["web", "paper"]
ClaimKind = Literal["reported_fact", "opinion", "hypothesis"]
Support = Literal["supported", "partly", "not_supported", "unchecked"]


class Query(BaseModel):
    text: str = Field(description="Short keyword query, 2 to 6 words")
    kind: QueryKind


class PlanDraft(BaseModel):
    queries: list[Query]


class Hit(BaseModel):
    """One search result, straight from a provider."""

    url: str
    title: str
    text: str
    provider: str
    published: str | None = None


class Source(Hit):
    id: str
    retrieved_at: str


class ClaimDraft(BaseModel):
    text: str
    kind: ClaimKind
    source_id: str
    quote: str = Field(description="Exact sentence copied from that source")


class ExtractDraft(BaseModel):
    claims: list[ClaimDraft]
    open_questions: list[str] = Field(description="What the sources do not answer")


class Claim(ClaimDraft):
    id: str
    quote_verified: bool  # set by code
    support: Support = "unchecked"  # a second model's opinion, not proof
    note: str = ""


class Judgement(BaseModel):
    claim_id: str
    support: Literal["supported", "partly", "not_supported"]
    note: str


class Contradiction(BaseModel):
    claim_ids: list[str]
    explanation: str


class JudgeDraft(BaseModel):
    judgements: list[Judgement]
    contradictions: list[Contradiction] = []
