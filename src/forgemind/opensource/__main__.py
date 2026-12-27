"""Plan a contribution for a GitHub issue (read-only: never comments, pushes or opens PRs)."""

import argparse
import logging
import sys

from dotenv import load_dotenv

from .. import memory
from ..core.context import Context
from ..core.runs import RunService, RunStore


def main(argv=None):
    parser = argparse.ArgumentParser(prog="forgemind.opensource")
    parser.add_argument("target", help="GitHub issue URL, or repo URL/local folder with --issue-text")
    parser.add_argument("--issue-text", default="", help="Pasted issue text (offline fallback)")
    parser.add_argument("--ref", default=None, help="Git ref when cloning a GitHub repository")
    parser.add_argument("--project", default=None)
    args = parser.parse_args(argv)
    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="  %(message)s")
    logging.getLogger("forgemind").setLevel(logging.INFO)
    inputs: dict = {"target": args.target}
    if args.issue_text:
        inputs["issue_text"] = args.issue_text
    if args.ref:
        inputs["ref"] = args.ref
    if args.project:
        inputs["project"] = args.project
    service = RunService(RunStore(memory.default_path()), Context)
    try:
        _, outcome = service.execute("opensource", inputs)
        print(outcome.markdown)
    except (ValueError, OSError, RuntimeError) as exc:
        sys.exit(f"Error: {exc}")


if __name__ == "__main__":
    main()
