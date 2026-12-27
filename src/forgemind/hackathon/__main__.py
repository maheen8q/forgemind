"""new | list | show | attach | run"""

import argparse
import json
import logging
import sys

from dotenv import load_dotenv

from .. import memory
from ..core.context import Context
from ..core.runs import RunService, RunStore
from . import graph
from .schemas import STAGES
from .store import SessionStore


def _print_view(view) -> None:
    s = view.session
    print(f"{s.id}  {s.name}  (project: {s.project})")
    if not view.runs:
        print("  no runs yet")
    for r in view.runs:
        flags = []
        if r.stale:
            flags.append(f"STALE: {r.stale_reason}")
        if r.superseded:
            flags.append("superseded")
        if r.input_run_ids:
            flags.append(f"inputs={','.join(r.input_run_ids)}")
        note = f"  [{'; '.join(flags)}]" if flags else ""
        print(f"  - {r.stage:<10} {r.run_id}  {r.status}{note}")
        if r.summary:
            print(f"      {r.summary}")
    if view.suggestions:
        print("Suggested next steps:")
        for sug in view.suggestions:
            refs = f" (from {', '.join(sug.based_on_run_ids)})" if sug.based_on_run_ids else ""
            print(f"  -> {sug.stage}: {sug.reason}{refs}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="forgemind.hackathon")
    sub = parser.add_subparsers(dest="command", required=True)
    new_cmd = sub.add_parser("new", help="create a hackathon session")
    new_cmd.add_argument("name")
    new_cmd.add_argument("--project", required=True)
    new_cmd.add_argument("--idea", default="")
    sub.add_parser("list")
    sub.add_parser("show").add_argument("session_id")
    att = sub.add_parser("attach", help="attach an existing run ID to a session")
    att.add_argument("session_id")
    att.add_argument("stage", choices=STAGES)
    att.add_argument("run_id")
    att.add_argument("--from-run", action="append", default=[])
    run_cmd = sub.add_parser("run", help="run one stage with session context attached")
    run_cmd.add_argument("session_id")
    run_cmd.add_argument("stage", choices=STAGES)
    run_cmd.add_argument("--inputs", required=True, help="JSON object of stage inputs")
    args = parser.parse_args(argv)
    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="  %(message)s")
    logging.getLogger("forgemind").setLevel(logging.INFO)
    db = memory.default_path()
    sessions = SessionStore(db)
    runs = RunStore(db)
    try:
        if args.command == "new":
            s = sessions.create(args.name, args.project, args.idea)
            print(s.id)
        elif args.command == "list":
            for s in sessions.list():
                print(f"{s.id}  {s.name}  (project: {s.project})")
        elif args.command == "show":
            view = graph.load_session_view(args.session_id, sessions, runs)
            if view is None:
                raise ValueError(f"no such session {args.session_id}")
            _print_view(view)
        elif args.command == "attach":
            if runs.get(args.run_id) is None:
                raise ValueError(f"no such run {args.run_id}")
            sessions.attach(args.session_id, args.stage, args.run_id, args.from_run)
            _print_view(graph.load_session_view(args.session_id, sessions, runs))
        else:
            raw = json.loads(args.inputs)
            if not isinstance(raw, dict):
                raise ValueError("--inputs must be a JSON object")
            inputs, used_ids = graph.prepare_stage_inputs(
                args.stage, raw, args.session_id, sessions, runs
            )
            service = RunService(runs, Context)
            try:
                job, outcome = service.execute(args.stage, inputs)
            except BaseException as exc:
                # Failed child runs are still attached so the user can see them,
                # while earlier succeeded results remain intact.
                recent = runs.recent(1)
                if recent and recent[0]["workflow"] == args.stage and recent[0]["status"] in ("failed", "interrupted"):
                    try:
                        sessions.attach(args.session_id, args.stage, recent[0]["id"], used_ids)
                    except ValueError:
                        pass
                raise
            sessions.attach(args.session_id, args.stage, job, used_ids)
            print(f"run {job}: {outcome.summary}")
            _print_view(graph.load_session_view(args.session_id, sessions, runs))
    except (ValueError, OSError, RuntimeError, json.JSONDecodeError) as exc:
        sys.exit(f"Error: {exc}")


if __name__ == "__main__":
    main()
