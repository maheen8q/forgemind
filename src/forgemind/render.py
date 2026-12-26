"""Turn results into Markdown."""


def markdown(findings, report, challenges=(), checks=()) -> str:
    out = ["# ForgeMind report", ""]
    if report is None:
        out += ["**No verdict:** synthesis did not run or failed. Findings are below.", ""]
    else:
        out += [f"**Verdict: {report.verdict}**", "", report.summary, "", f"_{report.review_note}_", ""]
        if report.failed_reviews:
            out += [f"**Missing reviews:** {', '.join(report.failed_reviews)}", ""]
        out += ["## Top risks", *[f"- {i}" for i in report.top_risks], ""]
        out += ["## Changes", *[f"{n}. {c}" for n, c in enumerate(report.changes, 1)], ""]
        if report.unresolved:
            out += ["## Unresolved challenges", *[f"- {u}" for u in report.unresolved], ""]
    if checks:
        out += ["## Computed by code (check the inputs)", *[f"- {c}" for c in checks], ""]
    if challenges:
        out += ["## Everything the critic raised"]
        for c in challenges:
            kind = "blocking" if c.blocking else "not blocking"
            out.append(f"- {c.id} ({c.target} {c.finding_id or 'missing item'}, {kind}): {c.question}")
        out.append("")
    out += ["## Findings"]
    for f in findings:
        out += [
            "",
            f"### {f.id} [{f.severity}] {f.title}",
            f"- Claim: {f.claim}",
            f"- Reasoning: {f.reasoning}",
            f"- Basis: {f.basis}",
        ]
        for e in f.evidence:
            mark = "found in proposal" if e.verified else "NOT FOUND in proposal"
            out.append(f'- Quote ({mark}): "{e.detail}"')
        out.append(f"- Action: {f.action}")
    return "\n".join(out) + "\n"
