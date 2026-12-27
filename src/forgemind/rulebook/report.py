"""The Markdown report. Order: what can disqualify you, then deadlines, then points."""


def markdown(state) -> str:
    rules = [r for r in state["rules"] if r["verified"]]
    criteria = sorted((c for c in state["criteria"] if c["verified"]),
                      key=lambda c: -(c["points"] or 0))
    checks = {x.id: x for x in state["rule_checks"]}
    out = ["# ForgeMind rulebook check", "",
           "_Quotes marked here were found in the document by code. The wording around them "
           "and any check of your idea are the model's judgement._", ""]

    if state["idea"].strip():
        problems = [(r, checks[r["id"]]) for r in rules
                    if r["id"] in checks and checks[r["id"]].status != "ok"]
        problems.sort(key=lambda p: ("breaks", "at_risk", "cannot_tell").index(p[1].status))
        unchecked = [r["id"] for r in rules if r["id"] not in checks]
        out += ["## Your idea against the rules"]
        for r, c in problems:
            out.append(f"- **{c.status.replace('_', ' ')}** ({r['id']}) {c.why} "
                       f"**Do:** {c.action}")
        if not problems:
            out.append("- No rule was flagged.")
        ok = sum(c.status == "ok" for c in checks.values())
        out.append(f"- {ok} rules judged ok; {len(unchecked)} not checked"
                   + (f" ({', '.join(unchecked)})" if unchecked else ""))
        out.append("")

    out += ["## Can disqualify you"]
    out += [f'- {r["id"]}: "{" ".join(r["quote"].split())}"'
            for r in rules if r["disqualifying"]] or ["- none identified"]
    out += ["", "## Deadlines"]
    out += [f'- **{d["when"]}**: {d["what"]}' for d in state["deadlines"] if d["verified"]] \
        or ["- none identified"]
    out += ["", "## Judging, biggest first", state["points"]]
    by_id = {x.id: x for x in state["criterion_checks"]}
    for c in criteria:
        points = f"{c['points']:g}" if c["points"] is not None else "?"
        out.append(f"- **{points}** {c['name']}")
        check = by_id.get(c["id"])
        if check:
            out += [f"  - Strength: {check.strength}", f"  - Gap: {check.gap}",
                    f"  - Do: {check.action}"]
        elif state["idea"].strip():
            out.append("  - not assessed")
    out += ["", "## Other requirements"]
    out += [f'- {r["id"]}: {r["text"]}' for r in rules if not r["disqualifying"]] or ["- none"]
    if state["missed"]:
        out += ["", "## Read these yourself (sound like rules, not extracted)",
                *[f"- {s}" for s in state["missed"]]]
    if state["unclear"]:
        out += ["", "## Ask the organisers", *[f"- {u}" for u in state["unclear"]]]
    bad = [x for x in state["rules"] + state["criteria"] + state["deadlines"]
           if not x["verified"]]
    if bad:
        out += ["", "## Rejected (quote not found in the document)",
                *[f'- {x["id"]}: {x["quote"]}' for x in bad]]
    if state["errors"]:
        out += ["", "## Problems", *[f"- {e}" for e in state["errors"]]]
    return "\n".join(out) + "\n"
