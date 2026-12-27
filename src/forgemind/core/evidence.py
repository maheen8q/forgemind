"""Shared cross-workflow evidence contract. Read-only view over saved run records."""

import json
from typing import Any

from pydantic import BaseModel


class EvidenceItem(BaseModel):
    """One piece of evidence linked back to the run that produced it."""

    id: str
    run_id: str
    workflow: str
    kind: str
    detail: str
    source: str
    verified: bool  # True only when deterministic code checked it
    support: str | None = None  # optional model judgement, kept distinct from verified


def _load_record(run_row: dict[str, Any]) -> dict[str, Any] | None:
    raw = run_row.get("record")
    if not raw:
        return None
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def extract_evidence(run_row: dict[str, Any]) -> list[EvidenceItem]:
    """Turn one saved run row into unified EvidenceItems without altering the workflow."""
    record = _load_record(run_row)
    if not record:
        return []
    run_id = str(run_row.get("id") or record.get("run_id") or "")
    workflow = str(run_row.get("workflow") or "")
    items: list[EvidenceItem] = []

    if workflow == "scrutiny":
        for i, check in enumerate(record.get("checks") or [], 1):
            items.append(EvidenceItem(
                id=f"CHK{i}",
                run_id=run_id,
                workflow=workflow,
                kind=str(check.get("kind") or "check"),
                detail=str(check.get("detail") or ""),
                source="proposal",
                verified=bool(check.get("verified")),
            ))
        for f in record.get("findings") or []:
            fid = str(f.get("id") or "")
            for j, ev in enumerate(f.get("evidence") or [], 1):
                items.append(EvidenceItem(
                    id=f"{fid}-E{j}",
                    run_id=run_id,
                    workflow=workflow,
                    kind=str(ev.get("kind") or "evidence"),
                    detail=str(ev.get("detail") or ""),
                    source=str(f.get("title") or "proposal"),
                    verified=bool(ev.get("verified")),
                    support=str(f.get("severity") or ""),
                ))

    elif workflow == "research":
        sources = {s.get("id"): s for s in (record.get("sources") or []) if isinstance(s, dict)}
        for c in record.get("claims") or []:
            sid = str(c.get("source_id") or "")
            src = sources.get(sid) or {}
            url = str(src.get("url") or "")
            label = f"{sid} {url}".strip() or sid
            items.append(EvidenceItem(
                id=str(c.get("id") or ""),
                run_id=run_id,
                workflow=workflow,
                kind="claim",
                detail=str(c.get("text") or ""),
                source=label,
                verified=bool(c.get("quote_verified")),
                support=str(c.get("support") or "unchecked"),
            ))

    elif workflow == "repository":
        commit = record.get("commit")
        at = f"@{str(commit)[:10]}" if commit else ""
        for i, f in enumerate(record.get("findings") or [], 1):
            path = str(f.get("path") or "")
            line = f.get("line")
            where = f"{path}:{line}{at}" if line is not None else f"{path}{at}"
            items.append(EvidenceItem(
                id=f"F{i}",
                run_id=run_id,
                workflow=workflow,
                kind="citation",
                detail=str(f.get("explanation") or ""),
                source=where,
                verified=bool(f.get("verified")),
                support=str(f.get("review") or "unreviewed"),
            ))

    elif workflow == "rulebook":
        for group, kind in (("rules", "rule"), ("criteria", "criterion"),
                            ("deadlines", "deadline")):
            for entry in record.get(group) or []:
                detail = entry.get("text") or entry.get("name") or entry.get("what") or ""
                items.append(EvidenceItem(
                    id=str(entry.get("id") or ""),
                    run_id=run_id,
                    workflow=workflow,
                    kind=kind,
                    detail=str(detail),
                    source="rulebook",
                    verified=bool(entry.get("verified")),
                ))

    elif workflow == "plan":
        for t in record.get("tasks") or []:
            tid = t.get("id")
            items.append(EvidenceItem(
                id=f"T{tid}",
                run_id=run_id,
                workflow=workflow,
                kind="task",
                detail=str(t.get("title") or ""),
                source="plan",
                verified=False,  # model-planned tasks are not deterministic facts
            ))

    elif workflow == "fix":
        proposal = record.get("proposal")
        dhash = record.get("diff_hash")
        if isinstance(proposal, dict):
            passed = bool((proposal.get("after") or {}).get("passed"))
            items.append(EvidenceItem(
                id="FIX1",
                run_id=run_id,
                workflow=workflow,
                kind="diff",
                detail=str(proposal.get("diagnosis") or ""),
                source=f"diff_hash:{str(dhash)[:12]}" if dhash else "fix",
                verified=passed,  # sandbox test run passed on a copy
                support="pass" if passed else "fail",
            ))

    elif workflow == "opensource":
        commit = record.get("commit")
        at = f"@{str(commit)[:10]}" if commit else ""
        for i, c in enumerate(record.get("citations") or [], 1):
            path = str(c.get("path") or "")
            line = c.get("line")
            where = f"{path}:{line}{at}" if line is not None else f"{path}{at}"
            items.append(EvidenceItem(
                id=f"OC{i}",
                run_id=run_id,
                workflow=workflow,
                kind="citation",
                detail=str(c.get("why") or ""),
                source=where,
                verified=bool(c.get("verified")),
            ))

    return items
