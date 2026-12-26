"""Pure checks: no LLM, no network."""

from itertools import zip_longest

from ..logic import quote_found
from .schemas import Claim, ClaimDraft, Hit, Source

MAX_SOURCES = 10
MIN_QUOTE_CHARS = 25  # a shorter fragment cannot carry a factual claim


def _key(hit: Hit) -> str:
    return hit.url.split("#")[0].rstrip("/").casefold()


def select_sources(batches: list[list[Hit]], retrieved_at: str) -> list[Source]:
    """Round-robin across searches so one cannot crowd out the rest; drop duplicates."""
    seen: set[str] = set()
    chosen: list[Source] = []
    for row in zip_longest(*batches):
        for hit in row:
            if hit is None or len(chosen) >= MAX_SOURCES:
                continue
            keys = {_key(hit), hit.title.casefold()}
            if keys & seen:
                continue
            seen |= keys
            chosen.append(Source(**hit.model_dump(), id=f"S{len(chosen) + 1}",
                                 retrieved_at=retrieved_at))
    return chosen


def make_claims(drafts: list[ClaimDraft], sources: list[Source]) -> list[Claim]:
    """A quote counts only if it is in the source the claim names."""
    by_id = {s.id: s for s in sources}
    return [
        Claim(
            **d.model_dump(),
            id=f"K{i}",
            quote_verified=d.source_id in by_id
            and quote_found(d.quote, by_id[d.source_id].text, MIN_QUOTE_CHARS),
        )
        for i, d in enumerate(drafts, 1)
    ]


def passage(quote: str, text: str, margin: int = 600) -> str:
    """The text around a verified quote, for the judge."""
    flat, needle = " ".join(text.split()), " ".join(quote.split())
    at = flat.casefold().find(needle.casefold())
    at = max(at, 0)
    return flat[max(0, at - margin) : at + len(needle) + margin]


def usable(claim: Claim) -> bool:
    return claim.quote_verified and claim.support in ("supported", "partly")
