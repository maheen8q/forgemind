"""The Markdown report of one investigation."""


def markdown(target, ref, state) -> str:
    out = ["# ForgeMind repository investigation", "", f"**Repository:** {target}"
           + (f" at `{ref}`" if ref else ""), "", f"**Question:** {state['question']}", ""]
    good = [f for f in state["findings"] if f.verified]
    bad = [f for f in state["findings"] if not f.verified]
    if not good:
        out += ["**No supported answer.**", ""]
    else:
        out += ["_Code checked that each line exists and was read. Whether the explanation "
                "is right is the model's judgement._", "", "## Findings"]
        for f in good:
            where = f" in `{f.symbol}`" if f.symbol else ""
            out += [f"- **{f.path}:{f.line}**{where}: {f.explanation}",
                    f"  - `{' '.join(f.quote.split()).replace('`', chr(39))}`",
                    f"  - **Cross-examination: {f.review}.** {f.review_note}".rstrip()]
        out.append("")
    if bad:
        out += ["## Rejected (line or code does not match)",
                *[f"- {f.path}:{f.line}: {f.explanation}" for f in bad], ""]
    if state["unsure"]:
        out += ["## Not established", *[f"- {u}" for u in state["unsure"]], ""]
    if state["errors"]:
        out += ["## Problems", *[f"- {e}" for e in state["errors"]], ""]
    out += ["## Code the model read", *[f"- {p}:{a}-{b}" for p, a, b in state["ranges"]]]
    return "\n".join(out) + "\n"
