"""The saved form of a run. Memory and evaluation will read these files.

Bump SCHEMA_VERSION when a field changes meaning or is removed.
"""

import hashlib
import uuid
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from . import logic, prompts
from .schemas import (
    Challenge,
    Evidence,
    Finding,
    ProblemDefinition,
    Report,
    Resolution,
    Response,
    Review,
    TeamContext,
)

SCHEMA_VERSION = 1


class RunRecord(BaseModel):
    schema_version: int
    run_id: str
    created_at: str
    project: str
    mode: str
    models: dict[str, str]
    input_hash: str
    prompt_hash: str
    proposal: str
    context: str
    team: TeamContext
    problem: ProblemDefinition | None
    checks: list[Evidence]
    reviews: list[Review]  # every round, not just the latest
    challenges: list[Challenge]
    resolutions: list[Resolution]
    responses: list[Response]
    findings: list[Finding]  # final ones
    report: Report | None
    tokens: int
    seconds: float


def fingerprint(*parts: str) -> str:
    return hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()[:16]


def prompt_hash() -> str:
    texts = [prompts.COMMON, prompts.INTAKE, *prompts.ROLE_PROMPTS.values(),
             prompts.CRITIC, prompts.REVISE, prompts.SYNTHESIS, prompts.BASELINE]
    return fingerprint(*texts)


def build(state, result, findings, report, *, project, mode, models, checks,
          tokens, seconds) -> RunRecord:
    critiques = result.get("critiques", [])
    now = datetime.now().astimezone()
    return RunRecord(
        schema_version=SCHEMA_VERSION,
        run_id=f"{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}",
        created_at=now.isoformat(timespec="seconds"),
        project=project,
        mode=mode,
        models=models,
        input_hash=fingerprint(state["proposal"], state["context"], state["team"].model_dump_json()),
        prompt_hash=prompt_hash(),
        proposal=state["proposal"],
        context=state["context"],
        team=state["team"],
        problem=result.get("problem"),
        checks=checks,
        reviews=result.get("reviews", []),
        challenges=logic.all_challenges(critiques),
        resolutions=[r for c in critiques for r in c.resolutions],
        responses=result.get("responses", []),
        findings=findings,
        report=report,
        tokens=tokens,
        seconds=round(seconds, 1),
    )


def save(run: RunRecord, markdown: str, folder: Path) -> Path:
    """Write <run_id>-<mode>.md and .json. Returns the Markdown path."""
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{run.run_id}-{run.mode}.md"
    out.write_text(markdown, encoding="utf-8")
    out.with_suffix(".json").write_text(run.model_dump_json(indent=1), encoding="utf-8")
    return out
