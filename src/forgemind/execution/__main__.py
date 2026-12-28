"""plan | tasks | status | build-sandbox | test | fix | apply"""

import argparse
import json
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv

from .. import memory
from ..core.context import Context
from ..core.runs import RunService, RunStore
from ..core.workflows import Outcome
from . import fix, sandbox
from .tasks import STATUSES, TaskStore


def show_tasks(store: TaskStore, project: str) -> None:
    tasks = store.tasks(project)
    done = {t.id for t in tasks if t.status == "done"}
    for t in tasks:
        ready = t.status == "todo" and set(t.depends_on) <= done
        needs = f"  (after {', '.join(map(str, t.depends_on))})" if t.depends_on else ""
        hrs = f" [{t.hours:g}h]" if t.hours is not None else ""
        print(f"{t.id:>3}  {t.status:<6}{'ready ' if ready else '      '}{t.title}{hrs}{needs}")
        print(f"                 done when: {t.acceptance}")
    if not tasks:
        print("no tasks")


def load_proposal(ref: str, store: RunStore | None = None
                  ) -> tuple[fix.Proposal, str | None, str | None]:
    """Load a proposal from a JSON file or a recorded fix run ID.
    Returns (proposal, expected_diff_hash, source_run_id).
    """
    path = Path(ref)
    if path.is_file():
        return fix.Proposal.model_validate_json(path.read_text(encoding="utf-8")), None, None
    if store is None:
        raise ValueError(f"no proposal file named {ref}")
    row = store.get(ref)
    if row is None:
        raise ValueError(f"no proposal file or fix run named {ref}")
    if row["workflow"] != "fix" or row["status"] != "succeeded" or not row["record"]:
        raise ValueError(f"run {ref} is not a finished fix run")
    if any(e["stage"] == "applied" for e in store.events(ref)):
        raise ValueError(f"fix run {ref} was already applied")
    record = json.loads(row["record"])
    raw = record.get("proposal")
    expected_hash = record.get("diff_hash")
    if not isinstance(raw, dict) or not isinstance(expected_hash, str) or not expected_hash:
        raise ValueError(f"fix run {ref} does not contain a verifiable proposal")
    if record.get("passed") is not True:
        raise ValueError("the tests did not pass with this fix, so it will not be applied")
    proposal = fix.Proposal.model_validate(raw)
    if record.get("root") and Path(proposal.root).resolve() != Path(record["root"]).resolve():
        raise ValueError("proposal root does not match the recorded run; run fix again")
    return proposal, expected_hash, ref


def record_apply(store: RunStore, proposal: fix.Proposal, changed: list[str],
                 actual_hash: str, source_ref: str, source_run_id: str | None = None) -> str:
    """Record an approved apply in run history without calling a model."""
    inputs = {"source": source_ref, "source_run_id": source_run_id,
              "root": proposal.root, "diff_hash": actual_hash}
    job = store.create("fix-apply", inputs, "cli")
    store.start(job)
    if source_run_id:
        store.event(source_run_id, "applied")
    store.event(job, "apply")
    files = ", ".join(changed)
    body = (f"# ForgeMind fix applied\n\n**Project:** {proposal.root}\n"
            f"**Source:** {source_ref}\n**Changed:** {files}\n\n"
            f"---\nrun={job} diff_hash={actual_hash[:12]}\n")
    record = {"schema_version": 1, "run_id": job, "source": source_ref,
              "source_run_id": source_run_id, "root": proposal.root,
              "changed": changed, "diff_hash": actual_hash}
    store.succeed(job, Outcome(job, "fix-apply", f"Applied: {files}", body, record))
    return job


def main(argv=None):
    parser = argparse.ArgumentParser(prog="forgemind.execution")
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", help="goal -> tasks (1 model call)")
    plan.add_argument("goal")
    plan.add_argument("--project", required=True)
    plan.add_argument("--capacity-hours", type=float, default=None)
    plan.add_argument("--replan", action="store_true",
                      help="replace unfinished tasks while keeping done tasks")
    plan.add_argument("--elapsed-hours", type=float, default=None,
                      help="wall-clock hackathon window in hours")
    plan.add_argument("--reserve-hours", type=float, default=None,
                      help="contingency reserve in person-hours kept unallocated")
    plan.add_argument("--max-revisions", type=int, default=0,
                      help="bounded validation-and-revision attempts (0-5)")
    plan.add_argument("--strict", action="store_true",
                      help="run full deterministic scheduling and constraint validation")
    sub.add_parser("tasks").add_argument("--project", required=True)
    status = sub.add_parser("status")
    status.add_argument("id", type=int)
    status.add_argument("value", choices=STATUSES)
    bs = sub.add_parser("build-sandbox", help="build base or requirements.txt sandbox image")
    bs.add_argument("folder", nargs="?", type=Path, default=None)
    sub.add_parser("test").add_argument("folder", type=Path)
    fix_cmd = sub.add_parser("fix", help="propose a fix (1 or 2 model calls)")
    fix_cmd.add_argument("folder", type=Path)
    fix_cmd.add_argument("--project", default=None)
    sub.add_parser("apply").add_argument("proposal", help="proposal JSON file or fix run ID")
    args = parser.parse_args(argv)
    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="  %(message)s")
    logging.getLogger("forgemind").setLevel(logging.INFO)
    try:
        if args.command == "build-sandbox":
            if args.folder is None:
                tag = sandbox.build_image()
                print(f"sandbox image ready: {tag}")
            else:
                folder = args.folder.resolve()
                if not folder.is_dir():
                    raise ValueError("build-sandbox needs a local folder")
                reqs = sandbox.read_requirements(folder)
                if not reqs:
                    tag = sandbox.build_image()
                    print(f"sandbox image ready: {tag}")
                else:
                    tag = f"{sandbox.IMAGE}:{sandbox.deps_hash(reqs)}"
                    print(f"Image to build: {tag}\nBinary packages only:")
                    print(reqs)
                    if input("Download these binary packages to build this image? "
                             "Type yes: ").strip().lower() != "yes":
                        print("not built")
                        return
                    tag = sandbox.build_image(folder)
                    print(f"sandbox image ready: {tag}")
        elif args.command == "test":
            run = sandbox.run_tests(args.folder.resolve())
            print(run.output)
            sys.exit(0 if run.passed else 1)
        elif args.command == "plan":
            service = RunService(RunStore(memory.default_path()), Context)
            inputs = {"goal": args.goal, "project": args.project, "replan": args.replan}
            if args.capacity_hours is not None:
                inputs["capacity_hours"] = args.capacity_hours
            if args.elapsed_hours is not None:
                inputs["elapsed_hours"] = args.elapsed_hours
            if args.reserve_hours is not None:
                inputs["reserve_hours"] = args.reserve_hours
            if args.max_revisions:
                inputs["max_revisions"] = args.max_revisions
            if args.strict:
                inputs["strict_validation"] = True
            _, outcome = service.execute("plan", inputs)
            for w in outcome.record.get("warnings") or []:
                print(w)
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
            service = RunService(RunStore(memory.default_path()), Context)
            inputs = {"folder": str(args.folder.resolve())}
            if args.project:
                inputs["project"] = args.project
            run_id, outcome = service.execute("fix", inputs)
            outcome.save(Path("runs"))
            saved_proposal = outcome.record.get("proposal")
            if saved_proposal is None:
                print("tests already pass")
                return
            proposal = fix.Proposal.model_validate(saved_proposal)
            print(f"\n{proposal.diagnosis}\n\n{proposal.diff}")
            print("tests with this fix:", "PASS" if proposal.after.passed else "STILL FAILING")
            if proposal.after.passed:
                print(f"nothing changed yet (run {run_id}). To apply: "
                      f"python -m forgemind.execution apply {run_id}")
            else:
                print(f"\n{proposal.after.output}\nnothing changed, and this fix cannot be applied")
        else:
            store = None if Path(args.proposal).is_file() else RunStore(memory.default_path())
            proposal, expected_hash, source_run_id = load_proposal(args.proposal, store)
            shown = fix.preview(proposal, expected_hash)
            print(f"in {proposal.root}:\n\n{shown}")
            if input("Apply this change? Type yes: ").strip().lower() != "yes":
                print("not applied")
                return
            changed = fix.apply(proposal, expected_hash)
            apply_store = store or RunStore(memory.default_path())
            apply_id = record_apply(apply_store, proposal, changed, fix.diff_hash(shown),
                                    args.proposal, source_run_id)
            print(f"changed: {', '.join(changed)} (recorded as {apply_id})")
    except (ValueError, OSError, RuntimeError) as exc:
        sys.exit(f"Error: {exc}")


if __name__ == "__main__":
    main()
