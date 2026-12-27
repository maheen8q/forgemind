"""plan | tasks | status | build-sandbox | test | fix | apply"""

import argparse
import logging
import sys
import uuid
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from .. import memory
from ..core.context import Context
from ..core.runs import RunService, RunStore
from . import fix, sandbox
from .tasks import STATUSES, TaskStore

def model():
    return Context().model()  # includes your backup models


def show_tasks(store: TaskStore, project: str) -> None:
    tasks = store.tasks(project)
    done = {t.id for t in tasks if t.status == "done"}
    for t in tasks:
        ready = t.status == "todo" and set(t.depends_on) <= done
        needs = f"  (after {', '.join(map(str, t.depends_on))})" if t.depends_on else ""
        print(f"{t.id:>3}  {t.status:<6}{'ready ' if ready else '      '}{t.title}{needs}")
        print(f"                 done when: {t.acceptance}")
    if not tasks:
        print("no tasks")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="forgemind.execution")
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", help="goal -> tasks (1 model call)")
    plan.add_argument("goal")
    plan.add_argument("--project", required=True)
    sub.add_parser("tasks").add_argument("--project", required=True)
    status = sub.add_parser("status")
    status.add_argument("id", type=int)
    status.add_argument("value", choices=STATUSES)
    sub.add_parser("build-sandbox", help="once; needs Docker running")
    sub.add_parser("test").add_argument("folder", type=Path)
    sub.add_parser("fix", help="propose a fix (1 or 2 model calls)").add_argument("folder", type=Path)
    sub.add_parser("apply").add_argument("proposal", type=Path)
    args = parser.parse_args(argv)

    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="  %(message)s")
    logging.getLogger("forgemind").setLevel(logging.INFO)
    try:
        if args.command == "build-sandbox":
            sandbox.build_image()
            print("sandbox image ready")
        elif args.command == "test":
            run = sandbox.run_tests(args.folder.resolve())
            print(run.output)
            sys.exit(0 if run.passed else 1)
        elif args.command == "plan":
            service = RunService(RunStore(memory.default_path()), Context)
            _, outcome = service.execute("plan", {"goal": args.goal, "project": args.project})
            outcome.save(Path("runs"))
            show_tasks(TaskStore(memory.default_path()), args.project)
        elif args.command == "tasks":
            show_tasks(TaskStore(memory.default_path()), args.project)
        elif args.command == "status":
            TaskStore(memory.default_path()).set_status(args.id, args.value)
            print(f"task {args.id}: {args.value}")
        elif args.command == "fix":
            if not args.folder.is_dir():
                raise ValueError("fix needs a local folder")
            proposal = fix.propose_fix(model(), args.folder, sandbox.run_tests)
            if proposal is None:
                print("tests already pass")
                return
            out = Path("runs") / f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}-fix.json"
            out.parent.mkdir(exist_ok=True)
            out.write_text(proposal.model_dump_json(indent=1), encoding="utf-8")
            print(f"\n{proposal.diagnosis}\n\n{proposal.diff}")
            print("tests with this fix:", "PASS" if proposal.after.passed else "STILL FAILING")
            if proposal.after.passed:
                print(f"nothing changed yet. To apply: python -m forgemind.execution apply {out}")
            else:
                print(f"\n{proposal.after.output}\nnothing changed, and this fix cannot be applied")
        else:
            proposal = fix.Proposal.model_validate_json(args.proposal.read_text(encoding="utf-8"))
            print(f"in {proposal.root}:\n\n{fix.preview(proposal)}")
            if input("Apply this change? Type yes: ").strip().lower() != "yes":
                print("not applied")
                return
            print("changed:", ", ".join(fix.apply(proposal)))
    except (ValueError, OSError, RuntimeError) as exc:
        sys.exit(f"Error: {exc}")


if __name__ == "__main__":
    main()
