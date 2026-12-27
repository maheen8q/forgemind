"""ask | answer"""

import argparse
import json
import logging
import sys

from dotenv import load_dotenv

from .. import memory
from ..core.context import Context
from ..core.evidence import extract_evidence
from ..core.runs import RunService, RunStore


def _context_from_run(store: RunStore, run_id: str) -> str:
    row = store.get(run_id)
    if row is None or row["status"] != "succeeded":
        raise ValueError(f"no finished run named {run_id}")
    lines = [f"[run={run_id}] {row['workflow']}: {row.get('summary') or ''}"]
    for item in extract_evidence(row)[:10]:
        mark = "verified" if item.verified else "unverified"
        lines.append(f"- {item.id} ({item.kind}, {mark}): {item.detail}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="forgemind.mentor")
    sub = parser.add_subparsers(dest="command", required=True)
    ask_cmd = sub.add_parser("ask", help="stage 1: ask one question (no answer generated)")
    ask_cmd.add_argument("topic")
    ask_cmd.add_argument("--project", default=None)
    ask_cmd.add_argument("--context", default="")
    ask_cmd.add_argument("--from-run", default=None, help="attach context from a finished run ID")
    ans_cmd = sub.add_parser("answer", help="stage 2: evaluate your answer and explain")
    ans_cmd.add_argument("question_run_id")
    ans_cmd.add_argument("answer", help="your answer text, or - to read from stdin")
    ans_cmd.add_argument("--project", default=None)
    args = parser.parse_args(argv)
    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="  %(message)s")
    logging.getLogger("forgemind").setLevel(logging.INFO)
    store = RunStore(memory.default_path())
    service = RunService(store, Context)
    try:
        if args.command == "ask":
            context = args.context
            if args.from_run:
                extra = _context_from_run(store, args.from_run)
                context = f"{context}\n\n{extra}".strip() if context.strip() else extra
            inputs = {"topic": args.topic, "context": context}
            if args.project:
                inputs["project"] = args.project
            run_id, outcome = service.execute("mentor", inputs)
            print(outcome.markdown)
            print(f"Answer when ready: python -m forgemind.mentor answer {run_id} \"your answer\"")
        else:
            text = sys.stdin.read() if args.answer == "-" else args.answer
            if not text.strip():
                raise ValueError("answer cannot be empty")
            inputs = {"question_run_id": args.question_run_id, "user_answer": text}
            if args.project:
                inputs["project"] = args.project
            _, outcome = service.execute("mentor", inputs)
            print(outcome.markdown)
    except (ValueError, OSError, RuntimeError, json.JSONDecodeError) as exc:
        sys.exit(f"Error: {exc}")


if __name__ == "__main__":
    main()
