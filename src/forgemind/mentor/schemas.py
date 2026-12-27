"""Typed contracts for the two-stage Mentor workflow. No web search."""

from typing import Literal

from pydantic import BaseModel, Field

Assessment = Literal["strong", "partial", "needs_work"]


class QuestionDraft(BaseModel):
    """Stage 1 output only: deliberately has no reference answer or explanation."""

    question: str = Field(description="One focused engineering question probing understanding")
    focus: str = Field(description="The core concept, trade-off or failure mode being tested")
    hint: str = Field(default="", description="Optional tiny nudge without giving away the answer")


class FeedbackDraft(BaseModel):
    """Stage 2 output: produced only after the user submits their own attempt."""

    assessment: Assessment
    what_you_got_right: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    explanation: str = Field(description="Clear explanation of the concept behind the decision")
    follow_up: str = Field(description="One concrete next question or small practice exercise")
