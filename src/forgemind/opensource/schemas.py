"""Typed contracts for open-source contribution planning. Strictly read-only."""

from typing import Literal

from pydantic import BaseModel, Field


class IssueData(BaseModel):
    """Issue text retrieved from GitHub (read-only) or pasted by the user."""

    url: str = ""
    repo_url: str = ""
    number: int | None = None
    title: str
    body: str = ""
    labels: list[str] = Field(default_factory=list)
    comments: list[str] = Field(default_factory=list)


class SearchPlanDraft(BaseModel):
    """Terms to search in the read-only repository index."""

    terms: list[str] = Field(default_factory=list, description="2 to 6 short code search terms")
    reads: list[str] = Field(default_factory=list, description="Up to 6 repo-relative file paths")


class CitationDraft(BaseModel):
    path: str = Field(description="Repo-relative file path from the index")
    line: int = Field(ge=1, description="1-based line number")
    quote: str = Field(description="Exact line or snippet from that file near that line")
    why: str = Field(description="Why this line matters for the issue")


class Citation(CitationDraft):
    verified: bool = False  # set by code only
    check_note: str = ""
    line_kind: Literal["code", "comment", "docstring", "other"] = "other"  # set by code only


class PlanOutputDraft(BaseModel):
    issue_summary: str
    scope: str = Field(description="Smallest honest change scope for a contributor")
    citations: list[CitationDraft] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    tests_to_add_or_run: list[str] = Field(default_factory=list)
    questions_for_maintainers: list[str] = Field(default_factory=list)
