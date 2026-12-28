"""python -m forgemind.memory add "We use SQLite" --kind decision --project forgemind"""

import argparse
import json
import sys
from pathlib import Path

from .store import KINDS, Store, default_path


def propose_record(store: Store, run: dict, project: str | None) -> list[int]:
    """Turn a scrutiny run record dict into proposals. Code only, no model call."""
    if not isinstance(run, dict) or not run.get("report") or "findings" not in run:
        raise ValueError("not a scrutiny run with a verdict")
    findings = {f["id"]: f for f in run["findings"]}
    project = project or run["project"]
    texts = []
    for finding_id in run["report"]["top_risks"]:
        finding = findings.get(finding_id)
        if not finding:
            continue
        texts.append(f"{finding['title']}: {finding['claim']}")
    return store.add_proposed_unique(texts, "problem", project, origin=run["run_id"])


def propose(store: Store, record: Path, project: str | None) -> list[int]:
    """Turn a saved scrutiny run's top risks into proposals. Code only, no model call."""
    run = json.loads(record.read_text(encoding="utf-8"))
    return propose_record(store, run, project)


def show(entries) -> None:
    for e in entries:
        flag = "" if e.status == "active" else f" ({e.status})"
        print(f"{e.id:>3}  {e.project or 'profile':<14} {e.kind:<10} {e.text}{flag}")
    if not entries:
        print("nothing stored")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="forgemind.memory", description="Project memory.")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="save something yourself")
    add.add_argument("text")
    add.add_argument("--kind", choices=KINDS, required=True)
    add.add_argument("--project")
    add.add_argument("--supersedes", type=int, help="id of the entry this replaces")
    lst = sub.add_parser("list")
    lst.add_argument("--project")
    lst.add_argument("--history", action="store_true", help="include replaced entries")
    rec = sub.add_parser("recall", help="what a run on this project would be given")
    rec.add_argument("query")
    rec.add_argument("--project")
    pro = sub.add_parser("propose", help="suggest entries from a saved run")
    pro.add_argument("record", type=Path, help="runs/<id>.json")
    pro.add_argument("--project")
    for name in ("approve", "forget"):
        sub.add_parser(name).add_argument("ids", type=int, nargs="+")
    args = parser.parse_args(argv)

    store = Store(default_path())
    try:
        if args.command == "add":
            new = store.add(args.text, args.kind, args.project, supersedes=args.supersedes)
            print(f"saved {new}")
        elif args.command == "list":
            show(store.entries(args.project, history=args.history))
        elif args.command == "recall":
            show(store.relevant(args.query, args.project))
        elif args.command == "propose":
            added = propose(store, args.record, args.project)
            show([store.get(i) for i in added])
            if added:
                print("\nNot used until you run: approve <ids>  (or forget <ids>)")
        else:
            for entry_id in args.ids:
                getattr(store, args.command)(entry_id)
                print(f"{args.command}: {entry_id}")
    except (ValueError, OSError) as exc:
        sys.exit(f"Error: {exc}")


if __name__ == "__main__":
    main()
