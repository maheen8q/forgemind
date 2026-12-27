"""Read a rulebook and check quotes against it. No LLM here."""

import re
from collections import Counter

EDGE_LINES = 3  # headers and footers live at the top or bottom of a page
RULE_WORDS = re.compile(
    r"\b(must|shall|prohibited|forbidden|disqualif\w*|not (?:be )?(?:allowed|permitted)|"
    r"may not|will not count|deadline|no later than)\b", re.I)


def _shape(line: str) -> str:
    return re.sub(r"\d+", "#", " ".join(line.split())).casefold()


def strip_headers(pages: list[str]) -> str:
    """Drop lines repeated at the edge of most pages: they split sentences in two."""
    split = [[line for line in p.splitlines() if line.strip()] for p in pages]
    if len(split) < 3:
        return "\n".join(pages)

    def edges(lines):
        return set(range(min(EDGE_LINES, len(lines)))) | set(
            range(max(0, len(lines) - EDGE_LINES), len(lines)))

    seen = Counter(s for lines in split for s in {_shape(lines[i]) for i in edges(lines)})
    repeated = {s for s, n in seen.items() if n > len(split) / 2}
    return "\n".join(
        line for lines in split for i, line in enumerate(lines)
        if not (i in edges(lines) and _shape(line) in repeated))


def read_document(path: str) -> str:
    if path.lower().endswith(".pdf"):
        from pypdf import PdfReader

        text = strip_headers([page.extract_text() or "" for page in PdfReader(path).pages])
    else:
        with open(path, encoding="utf-8-sig") as handle:
            text = handle.read()
    if not text.strip():
        raise ValueError(f"no text found in {path} (a scanned PDF needs OCR)")
    return text


def squash(text: str) -> str:
    """Ignore case, spacing, hyphens, bullets and quote styles, which PDFs mangle."""
    text = text.casefold().translate(str.maketrans("\u2018\u2019\u201c\u201d", "''\"\""))
    return re.sub(r"[\s\-\u2010-\u2015\u00ad\u2022]+", "", text)


def found(quote: str, document: str, min_chars: int = 8) -> bool:
    needle = squash(quote)
    return len(needle) >= min_chars and needle in squash(document)


def unwrap(text: str) -> str:
    """Rejoin wrapped prose, but keep short lines (headings, table rows) apart."""
    out: list[str] = []
    previous = ""
    for line in (raw.strip() for raw in text.splitlines()):
        if not line:
            continue
        wrapped = previous and not previous.endswith((".", "!", "?", ":")) and (
            line[0].islower() or len(previous) >= 60)
        if wrapped and not line.startswith("\u2022"):
            out[-1] += " " + line
        else:
            out.append(line)
        previous = line
    return "\n".join(out)


def uncaptured(document: str, quotes: list[str]) -> list[str]:
    """Sentences that sound like rules but that no extracted quote covers."""
    covered = [squash(q) for q in quotes if squash(q)]
    flat = unwrap(document)
    missed = []
    for piece in re.split(r"(?<=[.!?])\s+|\n|\u2022", flat):
        sentence = " ".join(piece.split())
        key = squash(sentence)
        if len(key) < 20 or not RULE_WORDS.search(sentence):
            continue
        if not any(q in key or key in q for q in covered) and sentence not in missed:
            missed.append(sentence)
    return missed
