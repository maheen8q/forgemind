"""The Markdown report of one investigation."""


def _dedupe_ranges(ranges) -> list[tuple[str, int, int]]:
    seen: set[tuple[str, int, int]] = set()
    out: list[tuple[str, int, int]] = []
    for item in ranges:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _excerpt(repo, path: str, start: int, end: int, max_lines: int = 3) -> str:
    if repo is None:
        return ""
    lines = repo.files.get(path)
    if not lines:
        return ""
    picked = []
    for ln in range(max(1, start), min(len(lines), end) + 1):
        text = lines[ln - 1].strip()
        if text:
            picked.append(text[:120].replace("`", "'"))
            if len(picked) >= max_lines:
                break
    return " / ".join(picked)


def markdown(target, ref, state, repo=None) -> str:
    out = [
        "# ForgeMind repository investigation",
        "",
        f"**Repository:** {target}" + (f" at `{ref}`" if ref else ""),
        "",
        f"**Question:** {state['question']}",
        "",
    ]

    good = [f for f in state["findings"] if f.verified]
    bad = [f for f in state["findings"] if not f.verified]
    ranges = _dedupe_ranges(state.get("ranges") or [])
    inv_status = state.get("investigation_status") or ("complete" if good else "insufficient_evidence")
    evidence_ok = state.get("evidence_sufficient")
    if evidence_ok is None:
        evidence_ok = bool(good)
    repo_kind = state.get("repo_kind") or (repo.repo_kind if repo is not None else "unknown")
    repo_status = state.get("repo_status") or "unknown"
    strategy = state.get("strategy") or "general"

    meta_lines = [
        f"- **Strategy:** {strategy}",
        f"- **Investigation status:** {inv_status}",
        f"- **Evidence sufficient:** {'yes' if evidence_ok else 'no'}",
        f"- **Repository kind:** {repo_kind}",
    ]
    if repo_status and repo_status != "unknown":
        meta_lines.append(f"- **Implementation status:** {repo_status}")
    if repo is not None:
        meta = repo.summary_metadata()
        kinds = ", ".join(f"{k}={v}" for k, v in meta["by_kind"].items()) or "none"
        meta_lines.append(
            f"- **Indexed:** {meta['total_files']} files ({kinds}), "
            f"{meta['total_symbols']} symbols, {meta['skipped_count']} skipped"
        )
    out += meta_lines + [""]

    cov = state.get("coverage") or {}
    if cov:
        out += [
            "## Investigation coverage",
            f"- **Selected candidates:** {cov.get('files_selected', 0)} "
            f"(read: {cov.get('files_read', 0)} — source: {cov.get('source_files_inspected', 0)}/"
            f"{cov.get('source_files_indexed', 0)}, tests: {cov.get('test_files_inspected', 0)}/"
            f"{cov.get('test_files_indexed', 0)}, docs: {cov.get('doc_files_inspected', 0)}, "
            f"config: {cov.get('config_files_inspected', 0)})",
            f"- **Symbols examined:** {cov.get('symbols_examined', 0)} / {cov.get('symbols_indexed', 0)}",
            f"- **Skipped files:** {cov.get('skipped_count', 0)}",
            f"- **Context budget used:** {cov.get('budget_chars_used', 0):,} / "
            f"{cov.get('budget_chars_limit', 0):,} chars",
            "",
        ]

    summary = (state.get("summary") or "").strip()
    if summary:
        out += ["## Overview", summary, ""]

    if not good:
        out += ["**No supported answer.**", ""]
    else:
        out += [
            "_Code checked that each cited line exists and was read. Whether the explanation "
            "is right is the model's judgement. Evidence tags distinguish verified implementation "
            "from documentation and configuration; finding limited protections does not prove the "
            "entire repository is secure._",
            "",
            "## Findings",
        ]
        for f in good:
            end_line = getattr(f, "end_line", None)
            loc = f"{f.path}:{f.line}" + (f"-{end_line}" if end_line and end_line > f.line else "")
            where = f" in `{f.symbol}`" if f.symbol else ""
            kind = getattr(f, "evidence_kind", "implementation")
            fkind = getattr(f, "finding_kind", "general")
            sev = getattr(f, "severity", "none")
            conf = getattr(f, "confidence", "medium")
            title = (getattr(f, "title", "") or "").strip()
            tags = [f"[{kind}]"]
            if fkind and fkind != "general":
                tags.append(f"[{fkind}]")
            if sev and sev != "none":
                tags.append(f"[severity: {sev}]")
            tag_str = " " + " ".join(tags)
            headline = f"{title} — {f.explanation}" if title else f.explanation
            out += [
                f"- **{loc}**{where}{tag_str}: {headline}",
                f"  - `{' '.join(f.quote.split()).replace('`', chr(39))}`",
            ]
            impact = (getattr(f, "impact", "") or "").strip()
            remediation = (getattr(f, "remediation", "") or "").strip()
            if impact:
                out.append(f"  - **Impact:** {impact}")
            if remediation:
                out.append(f"  - **Remediation:** {remediation}")
            out.append(
                f"  - **Confidence:** {conf} · **Cross-examination: {f.review}.** {f.review_note}".rstrip()
                if strategy == "security"
                else f"  - **Cross-examination: {f.review}.** {f.review_note}".rstrip()
            )
        out.append("")

    doc_conflicts = state.get("doc_conflicts") or []
    if doc_conflicts:
        out += ["## Conflicting or stale documentation"]
        for c in doc_conflicts:
            out.append(
                f"- **`{c['doc_path']}:{c['doc_line']}` ({c['technology']}):** "
                f"{c['contradiction']} Quote: `{str(c['claim']).replace('`', chr(39))}`"
            )
        out.append("")

    uninspected = state.get("uninspected_areas") or []
    if uninspected:
        out += [
            "## Uninspected areas",
            *[f"- `{u}`" if "/" in u or "." in u else f"- {u}" for u in uninspected[:20]],
            "",
        ]

    if bad:
        out += [
            "## Rejected (line or code does not match)",
            *[f"- {f.path}:{f.line}: {f.explanation}" for f in bad],
            "",
        ]
    if state["unsure"]:
        out += ["## Not established", *[f"- {u}" for u in state["unsure"]], ""]
    if state["errors"]:
        out += ["## Problems", *[f"- {e}" for e in state["errors"]], ""]

    cited_counts: dict[str, int] = {}
    for f in good:
        cited_counts[f.path] = cited_counts.get(f.path, 0) + 1

    out.append("## Files inspected")
    if not ranges:
        out.append("- None")
    else:
        for p, a, b in ranges:
            if repo is not None and p in repo.file_meta:
                info = repo.file_meta[p]
                cites = cited_counts.get(p, 0)
                cite_note = f", {cites} cited" if cites else ""
                red_note = f", {info.redacted} redacted" if getattr(info, "redacted", 0) else ""
                out.append(f"- `{p}:{a}-{b}` ({info.kind}, {info.lines} lines{red_note}{cite_note})")
                snippet = _excerpt(repo, p, a, b)
                if snippet:
                    out.append(f"  - Excerpt: `{snippet}`")
            else:
                out.append(f"- {p}:{a}-{b}")

    if repo is not None and repo.skipped_files:
        out += ["", "## Files skipped"]
        for s in repo.skipped_files:
            out.append(f"- `{s.path}`: {s.reason}")

    return "\n".join(out) + "\n"
