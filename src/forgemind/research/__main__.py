"""python -m forgemind.research "your question"  |  --check-search "keywords" """

import argparse
import logging
import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

from .. import memory
from ..core.context import Context
from ..core.runs import RunService, RunStore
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

    with httpx.Client(timeout=30, headers={"User-Agent": "ForgeMind/0.3"}) as client:
        if args.check_search:
            sys.exit(check_search(providers_from_env(os.environ, client), args.question))

    context = Path(args.context).read_text(encoding="utf-8-sig") if args.context else ""
    service = RunService(RunStore(memory.default_path()), Context)
    try:
        _, outcome = service.execute("research", {
            "question": args.question, "context": context, "project": args.project})
    except Exception as exc:
        sys.exit(f"\nRun failed: {type(exc).__name__}: {exc}")
    print(f"\n{outcome.summary}")
    print(f"Saved {outcome.save(Path('runs'))}")


if __name__ == "__main__":
    main()
