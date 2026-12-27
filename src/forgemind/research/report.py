"""The Markdown report and the JSON record of one research run."""

import uuid
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from .schemas import Claim, Contradiction, Query, Source, YieldStats
from .verify import usable

SCHEMA_VERSION = 1

REJECT_LABELS = {
    "bad_source_id": "named source not found",
    "too_short": "quote too short to verify",
    "quote_not_found": "quote not in the named source",
}


class ResearchRecord(BaseModel):
    schema_version: int
    run_id: str
    question: str
    context: str
    model: str
    queries: list[Query]
    sources: list[Source]  # includes the retrieved text, so claims can be re-checked
    claims: list[Claim]
    contradictions: list[Contradiction]
    open_questions: list[str]
    errors: list[str]
    yield_stats: YieldStats = Field(default_factory=YieldStats)
    tokens: int
    seconds: float


def build(state, *, model: str, tokens: int, seconds: float) -> ResearchRecord:
    keys = ("question", "context", "queries", "sources", "claims",
            "contradictions", "open_questions", "errors")
    return ResearchRecord(
        schema_version=SCHEMA_VERSION,
        run_id=f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}",
        model=model, tokens=tokens, seconds=round(seconds, 1),
        yield_stats=state.get("yield_stats") or YieldStats(),
        **{k: state[k] for k in keys},
    )


def _rejection_text(claim: Claim) -> str:
    if not claim.quote_verified:
        return REJECT_LABELS.get(claim.reject_reason or "quote_not_found",
                                 "quote not in the named source")
    if claim.support == "unchecked":
        return "support not checked"
    return f"not supported: {claim.note}"


def markdown(run: ResearchRecord) -> str:
    out = ["# ForgeMind research", "", f"**Question:** {run.question}", ""]
    good = [c for c in run.claims if usable(c)]
    rest = [c for c in run.claims if not usable(c)]
    if not good:
        out += ["**No supported answer.** Nothing below should be treated as established.", ""]
    else:
        out += ["_'Quote found' was checked by code. 'Supported' is a model's judgement: "
                "open the source before relying on it._", "", "## Findings"]
        for c in good:
            out.append(f"- **{c.id}** [{c.source_id}] ({c.kind}, {c.support}) {c.text}")
            out.append(f'  - Quote found in source: "{" ".join(c.quote.split())}"')
            if c.support == "partly":
                out.append(f"  - Caveat: {c.note}")
        out.append("")
    if rest:
        out += ["## Rejected or unchecked (do not cite)"]
        for c in rest:
            out.append(f"- {c.id} [{c.source_id}] {c.text} ({_rejection_text(c)})")
        out.append("")
    ys = run.yield_stats
    if ys.raw_hits or ys.sources_selected or ys.claims_drafted:
        capped = f", {ys.claims_capped} over cap" if ys.claims_capped else ""
        out += [
            "## Yield",
            f"- Sources: {ys.sources_selected} selected from {ys.raw_hits} raw hits",
            f"- Claims: {ys.claims_drafted} drafted, {ys.usable_claims} usable{capped}",
        ]
        if ys.rejected_by_reason:
            reasons = ", ".join(f"{k}={v}" for k, v in ys.rejected_by_reason.items())
            out.append(f"- Rejected: {reasons}")
        out.append("")
    if run.contradictions:
        out += ["## Contradictions (model judgement)",
                *[f"- {', '.join(x.claim_ids)}: {x.explanation}" for x in run.contradictions], ""]
    if run.open_questions:
        out += ["## Not answered by these sources", *[f"- {q}" for q in run.open_questions], ""]
    if run.errors:
        out += ["## Problems during this run", *[f"- {e}" for e in run.errors], ""]
    out += ["## Sources retrieved"]
    for s in run.sources:
        date = f", published {s.published[:10]}" if s.published else ""
        title = s.title.replace("[", "(").replace("]", ")")
        out.append(f"- [{s.id}] [{title}](<{s.url.replace('>', '%3E')}>) "
                   f"via {s.provider}{date}, retrieved {s.retrieved_at[:10]}")
    out += ["", f"---\nrun={run.run_id} model={run.model} tokens={run.tokens} "
                f"seconds={run.seconds:.0f}"]
    return "\n".join(out) + "\n"


def save(run: ResearchRecord, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{run.run_id}-research.md"
    out.write_text(markdown(run), encoding="utf-8")
    out.with_suffix(".json").write_text(run.model_dump_json(indent=1), encoding="utf-8")
    return out
