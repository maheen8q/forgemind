"""python -m forgemind.cli proposal.pdf --members 3 --hours 12"""

import argparse
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.runnables import RunnableLambda

from . import logic, nodes, render
from .graph import build_graph, initial_state
from .schemas import TeamContext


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
    args = parser.parse_args()

    load_dotenv()
    logging.basicConfig(level=logging.WARNING, format="  %(message)s")
    logging.getLogger("forgemind").setLevel(logging.INFO)

    model_name = os.getenv("FORGEMIND_MODEL", "google_genai:gemini-3.8-flash")
    try:
        model = init_chat_model(model_name, max_retries=1)
        critic_name = os.getenv("FORGEMIND_CRITIC_MODEL") or model_name
        critic_model = init_chat_model(critic_name, max_retries=1)
    except Exception as exc:
        sys.exit(f"Could not create model '{model_name}'. Check .env.\n{exc}")

    team = TeamContext(
        members=args.members,
        productive_hours_per_person=args.hours,
        skills=[s.strip() for s in args.skills.split(",") if s.strip()],
    )
    state = initial_state(
        read_text(args.proposal), team, read_text(args.context) if args.context else ""
    )

    usage = UsageMetadataCallbackHandler()
    config = {
        "callbacks": [usage],
        "max_concurrency": int(os.getenv("FORGEMIND_CONCURRENCY", "3")),
        "recursion_limit": 15,  # backstop; the longest normal path is 8 steps
    }
    start = time.time()
    challenges, checks = [], []
    try:
        if args.mode == "baseline":
            runner = RunnableLambda(lambda s: nodes.baseline(model, s))
            findings, report = runner.invoke(state, config)
        else:
            graph = build_graph(model, critic=args.mode == "critic", critic_model=critic_model)
            result = graph.invoke(state, config)
            challenges = logic.all_challenges(result["critiques"])
            latest = logic.latest_reviews(result["reviews"])
            findings = [f for r in latest.values() for f in r.findings]
            report = result["report"]
            checks = [logic.check_capacity(x) for x in result["problem"].capacity_claims]
    except Exception as exc:
        sys.exit(f"\nRun failed: {type(exc).__name__}: {exc}\nCheck your key, model name and network.")

    tokens = sum(u.get("total_tokens", 0) for u in usage.usage_metadata.values())
    used_critic = f" critic_model={critic_name}" if args.mode == "critic" else ""
    footer = f"\n---\nmode={args.mode} model={model_name}{used_critic} seconds={time.time() - start:.0f} tokens={tokens}\n"
    out = Path("runs") / f"{datetime.now():%Y%m%d-%H%M%S}-{args.mode}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text(render.markdown(findings, report, challenges, checks) + footer, encoding="utf-8")
    print(f"\nVerdict: {report.verdict if report else 'none'} | findings: {len(findings)}")
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
