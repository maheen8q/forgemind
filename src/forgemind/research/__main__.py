"""python -m forgemind.research "your question"  |  --check-search "keywords" """

import argparse
import logging
import os
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.callbacks import UsageMetadataCallbackHandler

from .. import memory
from . import report
from .graph import build_research_graph, initial_state
from .search import providers_from_env


def check_search(providers, query: str) -> int:
    """Test keys and network without spending any model quota."""
    failures = 0
    for p in providers:
        try:
            hits = p.search(query)
            print(f"{p.name}: OK, {len(hits)} results" + (f" | {hits[0].url}" if hits else ""))
        except Exception as exc:
            failures += 1
            print(f"{p.name}: FAILED, {exc}")
    if not any(p.kind == "web" for p in providers):
        print("tavily: not configured (set TAVILY_API_KEY in .env)")
    return 1 if failures else 0


def main():
    parser = argparse.ArgumentParser(description="Research a question with cited sources.")
    parser.add_argument("question")
    parser.add_argument("--context", help="file with background for planning the searches")
    parser.add_argument("--check-search", action="store_true",
                        help="only test the search providers (no model call)")
    parser.add_argument("--project", help="use this project's memory to plan the searches")
    args = parser.parse_args()

    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="  %(message)s")
    logging.getLogger("forgemind").setLevel(logging.INFO)

    with httpx.Client(timeout=30, headers={"User-Agent": "ForgeMind/0.2"}) as client:
        providers = providers_from_env(os.environ, client)
        if args.check_search:
            sys.exit(check_search(providers, args.question))
        name = os.getenv("FORGEMIND_MODEL", "google_genai:gemini-3.8-flash")
        context = Path(args.context).read_text(encoding="utf-8-sig") if args.context else ""
        recalled = memory.Store(memory.default_path()).relevant(args.question, args.project)
        if recalled:
            print(f"  memory: {', '.join(f'M{e.id}' for e in recalled)}")
            context = f"{context}\n\n{memory.context_block(recalled)}".strip()
        usage = UsageMetadataCallbackHandler()
        start = time.time()
        try:
            graph = build_research_graph(init_chat_model(name, max_retries=1), providers)
            state = graph.invoke(
                initial_state(args.question, context),
                {"callbacks": [usage],
                 "max_concurrency": int(os.getenv("FORGEMIND_CONCURRENCY", "3"))},
            )
        except Exception as exc:
            sys.exit(f"\nRun failed: {type(exc).__name__}: {exc}")
    tokens = sum(u.get("total_tokens", 0) for u in usage.usage_metadata.values())
    run = report.build(state, model=name, tokens=tokens, seconds=time.time() - start)
    out = report.save(run, Path("runs"))
    print(f"\nSources: {len(run.sources)} | claims: {len(run.claims)} | problems: {len(run.errors)}")
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
