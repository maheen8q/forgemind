"""python -m forgemind.cli proposal.pdf --members 3 --hours 12"""

import argparse
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model

from . import memory
from .core.context import Context
from .core.runs import RunService, RunStore


def _model(name: str):
    return init_chat_model(name, max_retries=1)


def read_text(path: str) -> str:
    if path.lower().endswith(".pdf"):
        from pypdf import PdfReader

        text = "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
    else:
        text = Path(path).read_text(encoding="utf-8-sig")
    if not text.strip():
        sys.exit(f"No text found in {path} (a scanned PDF needs OCR).")
    return text


def main():
    parser = argparse.ArgumentParser(description="Scrutinise a technical proposal.")
    parser.add_argument("proposal", help=".md, .txt or .pdf")
    parser.add_argument("--context", help="file with event rules, dates, judging criteria")
    parser.add_argument("--members", type=int, required=True)
    parser.add_argument("--hours", type=float, required=True, help="productive hours per person")
    parser.add_argument("--skills", default="", help="comma separated")
    parser.add_argument("--mode", choices=["baseline", "panel", "critic"], default="critic")
    parser.add_argument("--project", help="name to group runs by (default: file name)")
    parser.add_argument("--no-memory", action="store_true", help="ignore project memory")
    args = parser.parse_args()

    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="  %(message)s")
    logging.getLogger("forgemind").setLevel(logging.INFO)

    inputs = {
        "proposal": read_text(args.proposal),
        "context": read_text(args.context) if args.context else "",
        "members": args.members,
        "hours": args.hours,
        "skills": [s.strip() for s in args.skills.split(",") if s.strip()],
        "mode": args.mode,
        "project": args.project or Path(args.proposal).stem,
        "use_memory": not args.no_memory,
    }
    service = RunService(RunStore(memory.default_path()),
                         lambda: Context(model_factory=_model))
    try:
        _, outcome = service.execute("scrutiny", inputs)
    except Exception as exc:
        sys.exit(f"\nRun failed: {type(exc).__name__}: {exc}\nCheck your key, model name and network.")
    out = outcome.save(Path("runs"))
    print(f"\n{outcome.summary}")
    print(f"Saved {out} and {out.with_suffix('.json').name}")


if __name__ == "__main__":
    main()
