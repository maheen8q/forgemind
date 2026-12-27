"""Pure checks: no LLM, no network."""

from collections import Counter
from itertools import zip_longest

from ..logic import quote_found
from .schemas import Claim, ClaimDraft, Hit, RejectReason, Source, YieldStats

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


def _check_quote(source_id: str, quote: str,
                 by_id: dict[str, Source]) -> tuple[bool, RejectReason | None]:
    if source_id not in by_id:
        return False, "bad_source_id"
    needle = " ".join(quote.split()).casefold()
    if len(needle) < MIN_QUOTE_CHARS:
        return False, "too_short"
    if not quote_found(quote, by_id[source_id].text, MIN_QUOTE_CHARS):
        return False, "quote_not_found"
    return True, None


def make_claims(drafts: list[ClaimDraft], sources: list[Source]) -> list[Claim]:
    """A quote counts only if it is in the source the claim names."""
    by_id = {s.id: s for s in sources}
    claims: list[Claim] = []
    for i, d in enumerate(drafts, 1):
        ok, reason = _check_quote(d.source_id, d.quote, by_id)
        claims.append(Claim(**d.model_dump(), id=f"K{i}", quote_verified=ok, reject_reason=reason))
    return claims


def passage(quote: str, text: str, margin: int = 600) -> str:
    """The text around a verified quote, for the judge."""
    flat, needle = " ".join(text.split()), " ".join(quote.split())
    at = flat.casefold().find(needle.casefold())
    at = max(at, 0)
    return flat[max(0, at - margin) : at + len(needle) + margin]


def usable(claim: Claim) -> bool:
    return claim.quote_verified and claim.support in ("supported", "partly")


def yield_stats(batches: list[tuple[str, list[Hit]]], sources: list[Source],
                claims_drafted: int, claims: list[Claim]) -> YieldStats:
    """Count where sources and claims survive or drop out across the pipeline."""
    rejected: Counter[str] = Counter()
    good = 0
    for c in claims:
        if usable(c):
            good += 1
        elif not c.quote_verified:
            rejected[c.reject_reason or "quote_not_found"] += 1
        elif c.support == "not_supported":
            rejected["not_supported"] += 1
        else:
            rejected["unchecked"] += 1
    return YieldStats(
        raw_hits=sum(len(hits) for _, hits in batches),
        sources_selected=len(sources),
        claims_drafted=claims_drafted,
        claims_capped=max(0, claims_drafted - len(claims)),
        rejected_by_reason=dict(sorted(rejected.items())),
        usable_claims=good,
    )
