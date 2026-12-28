"""Shared evidence and adaptive hackathon orchestration with fake models. No network."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from forgemind import nodes
from forgemind.api.app import create_app
from forgemind.core.context import Context
from forgemind.core.evidence import extract_evidence
from forgemind.core.runs import RunService, RunStore
from forgemind.hackathon import graph, rules
from forgemind.hackathon.store import SessionStore


def _make_run(store: RunStore, workflow: str, *, status: str = "succeeded",
              summary: str = "ok", record: dict | None = None,
              error: str | None = None, project: str = "hack") -> str:
    job = store.create(workflow, {"project": project}, "cli")
    store.start(job)
    if status == "succeeded":
        from forgemind.core.workflows import Outcome
        store.succeed(job, Outcome(job, workflow, summary, "md\n", record or {}))
    else:
        store.fail(job, error or "boom", status=status)
    return job


def test_evidence_contract_normalizes_each_workflow_and_preserves_verification(tmp_path):
    store = RunStore(tmp_path / "m.db")
    r_id = _make_run(store, "research", record={
        "sources": [{"id": "S1", "url": "https://example.com/a"}],
        "claims": [
            {"id": "K1", "source_id": "S1", "text": "good",
             "quote_verified": True, "support": "supported"},
            {"id": "K2", "source_id": "S9", "text": "bad",
             "quote_verified": False, "support": "unchecked"},
        ],
    })
    rb_id = _make_run(store, "rulebook", record={
        "rules": [{"id": "R1", "text": "Open source", "verified": True}],
        "criteria": [{"id": "C1", "name": "Impact", "verified": False}],
        "deadlines": [],
    })
    repo_id = _make_run(store, "repository", record={
        "commit": "abcdef1234567890",
        "findings": [{"path": "app.py", "line": 42, "explanation": "entry",
                      "verified": True, "review": "holds"}],
    })
    ev_r = extract_evidence(store.get(r_id))
    assert [(e.id, e.run_id, e.verified, e.support) for e in ev_r] == [
        ("K1", r_id, True, "supported"),
        ("K2", r_id, False, "unchecked"),
    ]
    assert "https://example.com/a" in ev_r[0].source
    ev_rb = extract_evidence(store.get(rb_id))
    assert [(e.id, e.verified) for e in ev_rb] == [("R1", True), ("C1", False)]
    ev_repo = extract_evidence(store.get(repo_id))
    assert ev_repo[0].source == "app.py:42@abcdef1234" and ev_repo[0].verified is True


def test_new_rulebook_marks_downstream_stale_and_failed_run_preserves_prior(tmp_path):
    db = tmp_path / "m.db"
    runs, sessions = RunStore(db), SessionStore(db)
    s = sessions.create("Spring Hack", "hack")
    rb1 = _make_run(runs, "rulebook", record={"rules": [], "rule_checks": []})
    sc1 = _make_run(runs, "scrutiny", record={"findings": [], "report": {"verdict": "proceed"}})
    pl1 = _make_run(runs, "plan", record={"tasks": []})
    sessions.attach(s.id, "rulebook", rb1)
    sessions.attach(s.id, "scrutiny", sc1, [rb1])
    sessions.attach(s.id, "plan", pl1, [sc1])

    # A failed rulebook run must NOT mark scrutiny or plan stale.
    rb_fail = _make_run(runs, "rulebook", status="failed", error="quota")
    sessions.attach(s.id, "rulebook", rb_fail)
    view = graph.load_session_view(s.id, sessions, runs)
    assert view.stale_runs == []

    # A new succeeded rulebook run marks scrutiny and plan stale with its run ID.
    rb2 = _make_run(runs, "rulebook", record={"rules": [], "rule_checks": []})
    sessions.attach(s.id, "rulebook", rb2)
    view = graph.load_session_view(s.id, sessions, runs)
    stale = {r.stage: r.stale_reason for r in view.stale_runs}
    assert stale == {
        "scrutiny": f"new rulebook run {rb2}",
        "plan": f"new rulebook run {rb2}",
    }
    assert any(sug.stage == "scrutiny" and sc1 in sug.based_on_run_ids for sug in view.suggestions)


def test_feedback_rules_for_blocker_repo_finding_and_failed_fix(tmp_path):
    db = tmp_path / "m.db"
    runs, sessions = RunStore(db), SessionStore(db)
    s = sessions.create("Adaptive", "hack")

    # Scrutiny blocker -> suggests research and scrutiny redesign.
    sc = _make_run(runs, "scrutiny", record={
        "findings": [{"id": "T1", "severity": "blocker", "title": "No latency bound"}],
        "challenges": [],
        "resolutions": [],
        "report": {"verdict": "pivot", "unresolved": []},
    })
    sessions.attach(s.id, "scrutiny", sc)
    view = graph.load_session_view(s.id, sessions, runs)
    stages = {sug.stage for sug in view.suggestions}
    assert {"research", "scrutiny"} <= stages

    # Repository finding after a plan -> marks plan stale and suggests replanning.
    pl = _make_run(runs, "plan", record={"tasks": []})
    repo = _make_run(runs, "repository", record={
        "findings": [{"path": "core.py", "line": 10, "explanation": "x", "verified": True}],
    })
    sessions.attach(s.id, "plan", pl)
    sessions.attach(s.id, "repository", repo)
    view = graph.load_session_view(s.id, sessions, runs)
    assert any(r.stage == "plan" and r.stale for r in view.runs)
    assert any(sug.stage == "plan" and repo in sug.based_on_run_ids for sug in view.suggestions)

    # Failed fix -> suggests repository investigation and plan/design review.
    fx = _make_run(runs, "fix", record={
        "proposal": {"diagnosis": "still red", "after": {"passed": False}},
        "diff_hash": "abc",
        "passed": False,
    })
    sessions.attach(s.id, "fix", fx)
    view = graph.load_session_view(s.id, sessions, runs)
    fix_sugs = [sug.stage for sug in view.suggestions if fx in sug.based_on_run_ids]
    assert "repository" in fix_sugs and "plan" in fix_sugs


def test_child_context_passes_only_verified_items_with_run_ids(tmp_path):
    db = tmp_path / "m.db"
    runs, sessions = RunStore(db), SessionStore(db)
    s = sessions.create("Ctx", "hack")
    rb = _make_run(runs, "rulebook", record={
        "rules": [
            {"id": "R1", "text": "Public repo", "verified": True},
            {"id": "R2", "text": "Hallucinated rule", "verified": False},
        ],
        "criteria": [{"id": "C1", "name": "Demo", "points": 30, "verified": True}],
        "deadlines": [],
    })
    rs = _make_run(runs, "research", record={
        "sources": [{"id": "S1", "url": "https://example.com"}],
        "claims": [
            {"id": "K1", "source_id": "S1", "text": "Hybrid wins",
             "quote_verified": True, "support": "supported"},
            {"id": "K2", "source_id": "S1", "text": "Rejected claim",
             "quote_verified": False, "support": "unchecked"},
            {"id": "K3", "source_id": "S1", "text": "Unsupported claim",
             "quote_verified": True, "support": "not_supported"},
        ],
    })
    sessions.attach(s.id, "rulebook", rb)
    sessions.attach(s.id, "research", rs)
    inputs, used = graph.prepare_stage_inputs(
        "scrutiny", {"proposal": "idea", "members": 2, "hours": 8}, s.id, sessions, runs
    )
    assert used == [rb, rs]
    ctx = inputs["context"]
    assert f"[run={rb}]" in ctx and "Public repo" in ctx and "Hallucinated rule" not in ctx
    assert f"[run={rs}]" in ctx and "Hybrid wins" in ctx
    assert "Rejected claim" not in ctx and "Unsupported claim" not in ctx


def test_adaptive_session_api_end_to_end_and_security_guards(tmp_path, monkeypatch):
    from test_forgemind import FakeModel

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    store = RunStore(tmp_path / "m.db")
    service = RunService(
        store,
        lambda: Context(env={"FORGEMIND_BACKUP_MODEL": "none"},
                        model_factory=lambda name: FakeModel()),
    )
    client = TestClient(create_app(service))

    # Create session
    created = client.post("/api/sessions", json={
        "name": "Hackathon Run", "project": "flood", "idea": "Route alerts"
    })
    assert created.status_code == 201
    sid = created.json()["session"]["id"]
    assert created.json()["suggestions"][0]["stage"] == "rulebook"

    # Security guards preserved on session run-stage
    assert client.post(f"/api/sessions/{sid}/run-stage", json={
        "stage": "fix", "inputs": {"folder": "C:/Users/me"}
    }).status_code == 422
    assert client.post(f"/api/sessions/{sid}/run-stage", json={
        "stage": "repository", "inputs": {"target": "C:/Users/me", "question": "q?"}
    }).status_code == 422
    assert client.get("/api/sessions/missing").status_code == 404

    # Attach verified rulebook + research runs, then run scrutiny through the API
    rb = _make_run(store, "rulebook", project="flood", record={
        "rules": [{"id": "R1", "text": "Open source", "verified": True}],
        "criteria": [], "deadlines": [], "rule_checks": [],
    })
    rs = _make_run(store, "research", project="flood", record={
        "sources": [{"id": "S1", "url": "https://example.com"}],
        "claims": [{"id": "K1", "source_id": "S1", "text": "Flood maps exist",
                    "quote_verified": True, "support": "supported"}],
    })
    assert client.post(f"/api/sessions/{sid}/attach",
                       json={"stage": "rulebook", "run_id": rb}).status_code == 200
    assert client.post(f"/api/sessions/{sid}/attach",
                       json={"stage": "research", "run_id": rs}).status_code == 200

    started = client.post(f"/api/sessions/{sid}/run-stage", json={
        "stage": "scrutiny",
        "inputs": {"proposal": "A flood routing app.", "members": 3, "hours": 12},
    })
    assert started.status_code == 202
    sc_id = started.json()["run_id"]
    assert started.json()["input_run_ids"] == [rb, rs]

    # Wait for background scrutiny run to finish
    for _ in range(200):
        run = client.get(f"/api/runs/{sc_id}").json()
        if run["status"] not in ("queued", "running"):
            break
        time.sleep(0.02)
    assert run["status"] == "succeeded"
    assert f"[run={rb}]" in run["record"]["context"]
    assert f"[run={rs}]" in run["record"]["context"]

    view = client.get(f"/api/sessions/{sid}").json()
    assert len(view["runs"]) == 3
    assert any(e["run_id"] == rb and e["verified"] is True for e in view["evidence"])
    assert any(e["run_id"] == rs and e["verified"] is True for e in view["evidence"])


def test_run_stage_rolls_back_when_attach_or_enqueue_fails(tmp_path, monkeypatch):
    from test_forgemind import FakeModel

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    store = RunStore(tmp_path / "m.db")
    service = RunService(
        store,
        lambda: Context(env={"FORGEMIND_BACKUP_MODEL": "none"},
                        model_factory=lambda name: FakeModel()),
    )
    enqueued = []
    orig_enqueue = service.enqueue

    def track_enqueue(job, spec, inputs):
        enqueued.append(job)
        return orig_enqueue(job, spec, inputs)

    monkeypatch.setattr(service, "enqueue", track_enqueue)
    client = TestClient(create_app(service), raise_server_exceptions=False)
    sid = client.post("/api/sessions", json={
        "name": "Rollback Test", "project": "rbproj", "idea": "Test rollback"
    }).json()["session"]["id"]

    try:
        # 1. Atomic create_and_attach failure: nothing written and never enqueued.
        orig_create_and_attach = RunStore.create_and_attach

        def boom_create_and_attach(self, *args, **kwargs):
            raise RuntimeError("simulated attach failure")

        monkeypatch.setattr(RunStore, "create_and_attach", boom_create_and_attach)
        resp = client.post(f"/api/sessions/{sid}/run-stage", json={
            "stage": "scrutiny",
            "inputs": {"proposal": "A rollback proposal.", "members": 2, "hours": 6},
        })
        assert resp.status_code == 500
        assert store.recent(10) == []
        assert enqueued == []
        assert client.get(f"/api/sessions/{sid}").json()["runs"] == []

        # 2. Enqueue failure: session link is detached and queued run is deleted.
        monkeypatch.setattr(RunStore, "create_and_attach", orig_create_and_attach)

        def boom_enqueue(job, spec, inputs):
            raise RuntimeError("simulated enqueue failure")

        monkeypatch.setattr(service, "enqueue", boom_enqueue)
        resp2 = client.post(f"/api/sessions/{sid}/run-stage", json={
            "stage": "scrutiny",
            "inputs": {"proposal": "A second rollback proposal.", "members": 2, "hours": 6},
        })
        assert resp2.status_code == 500
        assert store.recent(10) == []
        assert client.get(f"/api/sessions/{sid}").json()["runs"] == []
    finally:
        service.shutdown(wait=True)


def test_no_class_shadows_builtin_types_without_future_annotations():
    """Python 3.11-3.13 evaluate class annotations eagerly; prevent shadowing (e.g., def list)."""
    import ast
    from pathlib import Path

    builtins_to_watch = {"list", "dict", "set", "tuple", "str", "int", "float", "bool", "type", "bytes"}
    src_root = Path(__file__).parents[1] / "src" / "forgemind"
    offenders = []
    for path in sorted(src_root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        has_future = any(
            isinstance(n, ast.ImportFrom) and n.module == "__future__"
            and any(a.name == "annotations" for a in n.names)
            for n in tree.body
        )
        if has_future:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for m in node.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name in builtins_to_watch:
                        offenders.append(f"{path.name}:{node.name}.{m.name}")
    assert offenders == [], f"Add `from __future__ import annotations` to: {offenders}"


def test_plan_receives_real_blockers_rules_research_and_repo_citations(tmp_path):
    db = tmp_path / "m.db"
    runs, sessions = RunStore(db), SessionStore(db)
    s = sessions.create("Spring Hack", "hack", idea="Offline flood routing")
    rb = _make_run(runs, "rulebook", summary="Rules: 1/1", record={
        "rules": [{"id": "R1", "text": "No pre-built code", "disqualifying": True, "verified": True}],
        "criteria": [{"id": "C1", "name": "Reliability", "points": 40, "verified": True}],
        "deadlines": [{"id": "D1", "what": "Demo", "when": "Day 2 12:00", "verified": True}],
        "rule_checks": [{"id": "R1", "status": "at_risk", "why": "reusing starter template"}],
    })
    rs = _make_run(runs, "research", summary="Sources: 1 | claims: 1", record={
        "claims": [
            {"id": "K1", "source_id": "S1", "text": "SQLite handles 1-user writes safely",
             "quote_verified": True, "support": "supported"},
            {"id": "K2", "source_id": "S2", "text": "REJECTED CLAIM",
             "quote_verified": False, "support": "unchecked"},
        ],
    })
    sc = _make_run(runs, "scrutiny", summary="Verdict: pivot | findings: 1", record={
        "findings": [
            {"id": "F1", "severity": "blocker", "title": "Needs a GPU you do not have",
             "claim": "Model requires 24GB VRAM", "action": "Switch to CPU model"},
        ],
        "report": {"verdict": "pivot", "summary": "Drop GPU requirement", "changes": ["Use SQLite + CPU"]},
    })
    rp = _make_run(runs, "repository", summary="Citations: 1/1", record={
        "commit": "abcdef123456",
        "findings": [
            {"path": "router.py", "line": 42, "explanation": "main routing loop",
             "verified": True, "review": "holds"},
            {"path": "ghost.py", "line": 9, "explanation": "SHOULD NOT APPEAR",
             "verified": False, "review": "disputed"},
        ],
    })
    for stage, rid in (("rulebook", rb), ("research", rs), ("scrutiny", sc), ("repository", rp)):
        sessions.attach(s.id, stage, rid)

    inputs, used = graph.prepare_stage_inputs("plan", {"goal": "Build MVP"}, s.id, sessions, runs)
    goal = inputs["goal"]
    assert set(used) == {rb, rs, sc, rp}
    assert "No pre-built code" in goal and "[disqualifying]" in goal
    assert "reusing starter template" in goal
    assert "SQLite handles 1-user writes safely" in goal and "REJECTED CLAIM" not in goal
    assert "Needs a GPU you do not have" in goal and "Switch to CPU model" in goal
    assert "router.py:42" in goal and "SHOULD NOT APPEAR" not in goal


def test_new_research_and_scrutiny_both_mark_existing_plan_stale(tmp_path):
    db = tmp_path / "m.db"
    runs, sessions = RunStore(db), SessionStore(db)
    s = sessions.create("Spring Hack", "hack")
    pl = _make_run(runs, "plan", record={"design": {"summary": "v1"}, "tasks": []})
    sessions.attach(s.id, "plan", pl)

    # New research marks plan stale.
    rs = _make_run(runs, "research", record={"claims": []})
    sessions.attach(s.id, "research", rs)
    v1 = graph.load_session_view(s.id, sessions, runs)
    assert [r.run_id for r in v1.stale_runs] == [pl]
    assert "research" in v1.stale_runs[0].stale_reason

    # Fresh plan clears staleness; then new scrutiny saying pivot marks it stale again.
    pl2 = _make_run(runs, "plan", record={"design": {"summary": "v2"}, "tasks": []})
    sessions.attach(s.id, "plan", pl2)
    sc = _make_run(runs, "scrutiny", record={"findings": [], "report": {"verdict": "pivot"}})
    sessions.attach(s.id, "scrutiny", sc)
    v2 = graph.load_session_view(s.id, sessions, runs)
    assert [r.run_id for r in v2.stale_runs] == [pl2]
    assert "scrutiny" in v2.stale_runs[0].stale_reason


def test_repository_stage_receives_idea_blockers_and_plan_design(tmp_path):
    db = tmp_path / "m.db"
    runs, sessions = RunStore(db), SessionStore(db)
    s = sessions.create("Spring Hack", "hack", idea="Offline flood routing")
    sc = _make_run(runs, "scrutiny", record={
        "findings": [{"id": "F1", "severity": "blocker", "title": "No offline map cache",
                      "claim": "Fails without Wi-Fi", "action": "Cache tiles locally"}],
        "report": {"verdict": "reduce_scope"},
    })
    pl = _make_run(runs, "plan", record={
        "design": {"summary": "Thin FastAPI + SQLite app",
                   "components": [{"name": "router", "responsibility": "shortest safe path"}]},
    })
    sessions.attach(s.id, "scrutiny", sc)
    sessions.attach(s.id, "plan", pl)

    inputs, used = graph.prepare_stage_inputs("repository", {"target": "https://github.com/o/r",
                                                             "question": "Where is routing?"},
                                              s.id, sessions, runs)
    q = inputs["question"]
    assert set(used) == {sc, pl}
    assert "Offline flood routing" in q
    assert "No offline map cache" in q
    assert "Thin FastAPI + SQLite app" in q
    assert "Component router: shortest safe path" in q
