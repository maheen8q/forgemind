"""python -m forgemind.repo https://github.com/owner/name "question" [--ref <commit>]"""

import argparse
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv

from .. import memory
from ..core.context import Context
from ..core.runs import RunService, RunStore
from .report import markdown  # noqa: F401  (re-exported)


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
    service = RunService(RunStore(memory.default_path()), Context)
    try:
        _, outcome = service.execute("repository", vars(args))
    except Exception as exc:
        sys.exit(f"\nRun failed: {type(exc).__name__}: {exc}")
    print(f"\n{outcome.summary}")
    print(f"Saved {outcome.save(Path('runs'))}")


if __name__ == "__main__":
    main()
