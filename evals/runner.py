"""Paced sequential evaluation runner for ForgeMind.

Never passes ``expected.md`` answer keys to any workflow or model prompt.
Usage:
    python evals/runner.py --offline
    python evals/runner.py --case rasta --mode panel --delay-seconds 4
    python evals/runner.py --include-demo-bug --delay-seconds 4
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from dotenv import load_dotenv

from forgemind import nodes
from forgemind.core.context import Context
from forgemind.core.runs import RunService, RunStore

CASES_DIR = Path(__file__).parent / "cases"
DEMO_BUG_DIR = Path(__file__).parent / "demo_bug"
OUT_DIR = Path("runs") / "evals"
PROPOSAL_CANDIDATES = ("proposal.pdf", "proposal.md", "proposal.txt")


@dataclass
class CaseResult:
    case: str
    workflow: str
    status: str
    passed: bool
    model_calls: int
    seconds: float
    summary: str
    checks: list[str] = field(default_factory=list)
    error: str | None = None
    models_used: dict[str, int] = field(default_factory=dict)
    failover_events: int = 0


def _read_proposal_text(path: Path) -> str:
    """Read a proposal file without ever touching sibling expected.md."""
    if path.name.casefold() == "expected.md":
        raise ValueError("refusing to read answer key expected.md as proposal input")
    if path.suffix.casefold() == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    return path.read_text(encoding="utf-8", errors="replace")


def discover_cases(cases_dir: Path = CASES_DIR, only: str | None = None) -> list[tuple[str, Path]]:
    """Return (case_name, proposal_path) pairs. Never returns expected.md."""
    if not cases_dir.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for entry in sorted(cases_dir.iterdir()):
        if not entry.is_dir():
            continue
        if only and entry.name != only:
            continue
        for candidate in PROPOSAL_CANDIDATES:
            p = entry / candidate
            if p.is_file():
                found.append((entry.name, p))
                break
    return found


def _models_breakdown(record: dict | None) -> dict[str, int]:
    counts: dict[str, int] = {}
    if not isinstance(record, dict):
        return counts
    calls = record.get("model_calls")
    if isinstance(calls, list):
        for item in calls:
            if isinstance(item, dict) and item.get("model"):
                m = str(item["model"])
                counts[m] = counts.get(m, 0) + 1
    return counts


def _is_quota_error(error: str | None) -> bool:
    if not error:
        return False
    low = error.lower()
    return any(tok in low for tok in (
        "quotaexhausted",
        "perday",
        "daily quota",
        "all models unavailable",
        "api key required",
        "missing api key",
    ))


def _count_failovers(store: RunStore, run_id: str) -> int:
    return sum(
        1 for ev in store.events(run_id)
        if str(ev.get("stage", "")).startswith(("daily limit reached:", "model unavailable:"))
    )


def _count_model_calls(record: dict | None) -> int:
    if not isinstance(record, dict):
        return 0
    calls = record.get("model_calls")
    if isinstance(calls, list):
        return len(calls)
    return 0


def _evaluate_scrutiny(record: dict | None) -> tuple[bool, list[str]]:
    checks: list[str] = []
    if not isinstance(record, dict):
        return False, ["missing record"]
    findings = record.get("findings")
    has_findings = isinstance(findings, list)
    checks.append(f"findings_list={has_findings}")
    has_report = isinstance(record.get("report"), dict)
    checks.append(f"report_dict={has_report}")
    has_models = isinstance(record.get("model_calls"), list)
    checks.append(f"model_calls_tracked={has_models}")
    if has_findings:
        bad_ver = sum(
            1 for f in findings
            if any(not isinstance(e.get("verified"), bool) for e in (f.get("evidence") or []))
        )
        checks.append(f"evidence_typed={bad_ver == 0}")
        ok = has_report and has_models and bad_ver == 0
    else:
        ok = False
    return ok, checks


def run_scrutiny_case(
    service: RunService,
    name: str,
    proposal_text: str,
    *,
    mode: str = "panel",
    members: int = 3,
    hours: float = 12.0,
) -> CaseResult:
    started = time.perf_counter()
    try:
        job, outcome = service.execute(
            "scrutiny",
            {
                "proposal": proposal_text,
                "members": members,
                "hours": hours,
                "mode": mode,
                "project": f"eval-{name}",
            },
            source="eval",
        )
        row = service.store.get(job) or {}
        raw_record = row.get("record")
        if isinstance(raw_record, str):
            record = json.loads(raw_record)
        else:
            record = raw_record or outcome.record
        passed, checks = _evaluate_scrutiny(record)
        return CaseResult(
            case=name,
            workflow=f"scrutiny:{mode}",
            status=row.get("status", "unknown"),
            passed=passed and row.get("status") == "succeeded",
            model_calls=_count_model_calls(record),
            seconds=round(time.perf_counter() - started, 3),
            summary=outcome.summary,
            checks=checks,
            models_used=_models_breakdown(record),
            failover_events=_count_failovers(service.store, job),
        )
    except Exception as exc:  # noqa: BLE001 - record failures per case
        return CaseResult(
            case=name,
            workflow=f"scrutiny:{mode}",
            status="failed",
            passed=False,
            model_calls=0,
            seconds=round(time.perf_counter() - started, 3),
            summary="",
            error=f"{type(exc).__name__}: {exc}",
        )


def run_offline_suite(
    model_factory: Callable,
    *,
    cases_dir: Path = CASES_DIR,
    delay_seconds: float = 0.0,
) -> list[CaseResult]:
    """Run deterministic offline eval cases using the supplied fake model factory."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "eval.db"
        store = RunStore(db)
        service = RunService(
            store,
            lambda: Context(
                env={
                    "FORGEMIND_MODEL": "offline-eval",
                    "FORGEMIND_BACKUP_MODEL": "none",
                    "FORGEMIND_MEMORY": str(db),
                },
                model_factory=model_factory,
            ),
        )
        results: list[CaseResult] = []
        discovered = discover_cases(cases_dir)
        targets: list[tuple[str, str]] = [
            (name, _read_proposal_text(path)) for name, path in discovered
        ]
        if not targets:
            targets = [
                ("synthetic-flood", "A flood routing app built by 3 students in 12 hours using OpenStreetMap."),
                ("synthetic-clinic", "A clinic triage tracker for 2 developers over 8 hours with SQLite storage."),
            ]
        for idx, (name, text) in enumerate(targets):
            if idx > 0 and delay_seconds > 0:
                time.sleep(delay_seconds)
            results.append(run_scrutiny_case(service, name, text, mode="panel"))
        return results


def _offline_fake_model(_name: str):
    """Minimal built-in fake model for `python evals/runner.py --offline`."""
    from langchain_core.runnables import RunnableLambda
    from forgemind.schemas import (
        CritiqueDraft,
        FindingDraft,
        ProblemDefinition,
        ReviewDraft,
        SynthesisDraft,
        TeamContext,
    )

    class _Fake:
        def with_structured_output(self, schema):
            def reply(_messages):
                if schema is ProblemDefinition:
                    return ProblemDefinition(
                        statement="Offline eval problem",
                        requirements=[],
                        constraints=[],
                        assumptions=[],
                        unknowns=[],
                        success_criteria=[],
                    )
                if schema is ReviewDraft:
                    return ReviewDraft(findings=[
                        FindingDraft(
                            title="Scope vs time budget",
                            severity="major",
                            claim="Scope may exceed team hours.",
                            reasoning="Check MVP cut list against hours.",
                            basis="inference",
                            quote=None,
                            action="Trim to one working end-to-end flow.",
                        ),
                    ])
                if schema is CritiqueDraft:
                    return CritiqueDraft(resolutions=[], challenges=[])
                if schema is SynthesisDraft:
                    return SynthesisDraft(
                        verdict="reduce_scope",
                        summary="Offline synthetic synthesis.",
                        top_risks=[],
                        changes=["Cut optional features."],
                    )
                if schema is TeamContext:
                    return TeamContext(
                        members=3,
                        productive_hours_per_person=12.0,
                        skills=[],
                    )
                return schema()

            return RunnableLambda(reply)

    return _Fake()


def run_stress_cases(
    service: RunService,
    targets: list[tuple[str, str]],
    *,
    mode: str = "panel",
    repeats: int = 1,
    delay_seconds: float = 0.0,
    stop_on_quota: bool = True,
) -> list[CaseResult]:
    """Run cases sequentially for quota stress testing; stops early when quota is exhausted."""
    results: list[CaseResult] = []
    step = 0
    for r_idx in range(max(1, repeats)):
        for name, text in targets:
            if step > 0 and delay_seconds > 0:
                time.sleep(delay_seconds)
            label = name if repeats == 1 else f"{name}#r{r_idx + 1}"
            res = run_scrutiny_case(service, label, text, mode=mode)
            results.append(res)
            step += 1
            if stop_on_quota and not res.passed and _is_quota_error(res.error):
                return results
    return results


def format_table(results: list[CaseResult]) -> str:
    lines = [
        "| Case | Workflow | Status | Pass | Calls | Failovers | Seconds | Models | Summary / Error |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | --- | --- |",
    ]
    for r in results:
        note = r.error or r.summary or "-"
        models = ", ".join(f"{k}:{v}" for k, v in sorted(r.models_used.items())) or "-"
        lines.append(
            f"| {r.case} | {r.workflow} | {r.status} | {'PASS' if r.passed else 'FAIL'} "
            f"| {r.model_calls} | {r.failover_events} | {r.seconds:.2f} | {models} | {note} |"
        )
    passed = sum(1 for r in results if r.passed)
    lines.append("")
    lines.append(f"Total: {passed}/{len(results)} passed")
    return "\n".join(lines)


def write_report(results: list[CaseResult], out_dir: Path = OUT_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = out_dir / f"eval-{stamp}.json"
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "passed": sum(1 for r in results if r.passed),
        "total": len(results),
        "results": [asdict(r) for r in results],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Paced sequential evaluation runner for ForgeMind")
    parser.add_argument("--offline", action="store_true", help="Run with built-in fake model (no API key)")
    parser.add_argument("--case", help="Run only one folder under evals/cases/")
    parser.add_argument("--mode", default="panel", choices=("baseline", "panel", "critic"))
    parser.add_argument("--delay-seconds", type=float, default=4.0, help="Pause between live cases")
    parser.add_argument("--no-write", action="store_true", help="Skip saving JSON report under runs/evals/")
    parser.add_argument("--repeats", type=int, default=1, help="Repeat each case N times for quota stress checks")
    parser.add_argument("--stop-on-quota", action="store_true", help="Stop immediately when all models hit daily quota")
    args = parser.parse_args(argv)

    if args.offline:
        orig_waits = nodes.RETRY_WAITS
        nodes.RETRY_WAITS = (0, 0)
        try:
            results = run_offline_suite(_offline_fake_model, delay_seconds=0.0)
        finally:
            nodes.RETRY_WAITS = orig_waits
    else:
        load_dotenv()
        cases = discover_cases(CASES_DIR, only=args.case)
        if not cases:
            print(
                "No proposal.{pdf,md,txt} files found under evals/cases/. "
                "Place original proposals alongside expected.md, or run with --offline.",
                file=sys.stderr,
            )
            return 2
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = Path(tmp) / "eval-live.db"
            service = RunService(RunStore(db), Context)
            results = []
            stop_quota = args.stop_on_quota or args.repeats > 1
            results = run_stress_cases(
                service,
                [(name, _read_proposal_text(path)) for name, path in cases],
                mode=args.mode,
                repeats=max(1, args.repeats),
                delay_seconds=args.delay_seconds,
                stop_on_quota=stop_quota,
            )

    print(format_table(results))
    if not args.no_write:
        report_path = write_report(results)
        print(f"\nSaved report: {report_path}")
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
