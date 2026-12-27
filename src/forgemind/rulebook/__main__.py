"""python -m forgemind.rulebook rules.pdf [--idea idea.md] [--project name]"""

import argparse
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv

from .. import memory
from ..core.context import Context
from ..core.runs import RunService, RunStore
from .document import read_document


def main():
    parser = argparse.ArgumentParser(description="Check a rulebook or brief, and your idea.")
    parser.add_argument("rulebook", help=".pdf, .md or .txt")
    parser.add_argument("--idea", help="file describing what you plan to build")
    parser.add_argument("--project", help="name of the event or project")
    args = parser.parse_args()

    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="  %(message)s")
    logging.getLogger("forgemind").setLevel(logging.INFO)
    service = RunService(RunStore(memory.default_path()), Context)
    try:
        _, outcome = service.execute("rulebook", {
            "rulebook": read_document(args.rulebook),
            "idea": read_document(args.idea) if args.idea else "",
            "project": args.project or Path(args.rulebook).stem})
    except Exception as exc:
        sys.exit(f"\nRun failed: {type(exc).__name__}: {exc}")
    print(f"\n{outcome.summary}")
    print(f"Saved {outcome.save(Path('runs'))}")


if __name__ == "__main__":
    main()
