"""python -m forgemind.repo https://github.com/owner/name "question" [--ref <commit>]"""

import argparse
import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.callbacks import UsageMetadataCallbackHandler

from .. import memory
from .graph import build_repo_graph, initial_state
from .source import Repo, RepoError, fetch


def markdown(target, ref, state) -> str:
    out = ["# ForgeMind repository investigation", "", f"**Repository:** {target}"
           + (f" at `{ref}`" if ref else ""), f"**Question:** {state['question']}", ""]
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
                    f"  - `{' '.join(f.quote.split()).replace('`', chr(39))}`"]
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


def main():
    parser = argparse.ArgumentParser(description="Investigate a repository, read-only.")
    parser.add_argument("target", help="GitHub URL or local folder")
    parser.add_argument("question")
    parser.add_argument("--ref", help="full commit id, tag or branch (GitHub only)")
    parser.add_argument("--project", help="use this project's memory")
    args = parser.parse_args()

    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="  %(message)s")
    logging.getLogger("forgemind").setLevel(logging.INFO)
    try:
        repo = Repo(fetch(args.target, args.ref, Path(".forgemind") / "repos"))
    except RepoError as exc:
        sys.exit(f"Error: {exc}")
    print(f"  indexed {len(repo.files)} files, {len(repo.symbols)} symbols")

    question = args.question
    recalled = memory.Store(memory.default_path()).relevant(question, args.project)
    if recalled:
        print(f"  memory: {', '.join(f'M{e.id}' for e in recalled)}")
        question += "\n\n" + memory.context_block(recalled)

    name = os.getenv("FORGEMIND_MODEL", "google_genai:gemini-3.8-flash")
    usage = UsageMetadataCallbackHandler()
    start = time.time()
    try:
        graph = build_repo_graph(init_chat_model(name, max_retries=1), repo)
        state = graph.invoke(initial_state(question),
                             {"callbacks": [usage], "recursion_limit": 15})
    except Exception as exc:
        sys.exit(f"\nRun failed: {type(exc).__name__}: {exc}")

    tokens = sum(u.get("total_tokens", 0) for u in usage.usage_metadata.values())
    run_id = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
    footer = (f"\n---\nrun={run_id} model={name} tokens={tokens} "
              f"seconds={time.time() - start:.0f}\n")
    folder = Path("runs")
    folder.mkdir(exist_ok=True)
    out = folder / f"{run_id}-repo.md"
    out.write_text(markdown(args.target, args.ref, state) + footer, encoding="utf-8")
    record = {**state, "findings": [f.model_dump() for f in state["findings"]],
              "schema_version": 1, "run_id": run_id, "target": args.target, "ref": args.ref,
              "model": name, "tokens": tokens}
    out.with_suffix(".json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    print(f"\nSaved {out}")


if __name__ == "__main__":
    main()
