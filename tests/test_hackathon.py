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
    assert inputs["goal"] == "Build MVP"
    constraints = inputs["constraints"]
    assert set(used) == {rb, rs, sc, rp}
    assert set(inputs["upstream_run_ids"]) == {rb, rs, sc, rp}
    assert "No pre-built code" in constraints and "[disqualifying]" in constraints
    assert "reusing starter template" in constraints
    assert "SQLite handles 1-user writes safely" in constraints and "REJECTED CLAIM" not in constraints
    assert "Needs a GPU you do not have" in constraints and "Switch to CPU model" in constraints
    assert "router.py:42" in constraints and "SHOULD NOT APPEAR" not in constraints
    assert any("F1 (blocker)" in item for item in inputs["required_constraints"])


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


def test_session_store_migrates_legacy_table_and_updates_profile(tmp_path):
    import sqlite3
    from contextlib import closing

    db = tmp_path / "legacy.db"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "CREATE TABLE sessions ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL, project TEXT NOT NULL, "
            "idea TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO sessions (id, name, project, idea, created_at) "
            "VALUES ('ses-old', 'Old Hack', 'old', 'Initial idea', '2026-01-01T00:00:00+00:00')"
        )
    store = SessionStore(db)
    loaded = store.get("ses-old")
    assert loaded is not None
    assert loaded.members is None and loaded.hours is None
    assert loaded.deadline == "" and loaded.repo_url == ""

    updated = store.update_profile(
        "ses-old",
        members=4,
        hours=10.5,
        deadline="Sun 14:00",
        repo_url="https://github.com/acme/demo",
    )
    assert updated is not None
    assert updated.members == 4 and updated.hours == 10.5
    assert updated.deadline == "Sun 14:00"
    assert updated.repo_url == "https://github.com/acme/demo"
    assert updated.idea == "Initial idea"

    # Explicit None clears optional numeric fields without touching other fields.
    cleared = store.update_profile("ses-old", members=None)
    assert cleared is not None and cleared.members is None and cleared.hours == 10.5


def test_prepare_stage_inputs_applies_session_profile_defaults(tmp_path):
    db = tmp_path / "m.db"
    runs, sessions = RunStore(db), SessionStore(db)
    s = sessions.create(
        "Spring Hack",
        "flood",
        idea="Offline flood alert app",
        members=3,
        hours=8,
        deadline="Sun 14:00",
        repo_url="https://github.com/acme/flood",
    )
    sc_in, _ = graph.prepare_stage_inputs("scrutiny", {}, s.id, sessions, runs)
    assert sc_in["proposal"] == "Offline flood alert app"
    assert sc_in["members"] == 3 and sc_in["hours"] == 8
    assert "Session deadline: Sun 14:00" in sc_in["context"]

    pl_in, _ = graph.prepare_stage_inputs("plan", {}, s.id, sessions, runs)
    assert pl_in["goal"].startswith("Offline flood alert app")
    assert "Session deadline: Sun 14:00" in pl_in["goal"]
    assert pl_in["capacity_hours"] == 24

    # Explicit caller values win over profile defaults.
    pl_override, _ = graph.prepare_stage_inputs(
        "plan", {"goal": "Custom goal", "capacity_hours": 10}, s.id, sessions, runs
    )
    assert pl_override["goal"].startswith("Custom goal")
    assert pl_override["capacity_hours"] == 10

    rp_in, _ = graph.prepare_stage_inputs(
        "repository", {"question": "Where is routing?"}, s.id, sessions, runs
    )
    assert rp_in["target"] == "https://github.com/acme/flood"
    assert "Offline flood alert app" in rp_in["question"]


def test_session_view_exposes_scrutiny_blockers_when_fresh(tmp_path):
    db = tmp_path / "m.db"
    runs, sessions = RunStore(db), SessionStore(db)
    s = sessions.create("Spring Hack", "hack", idea="GPU-free triage")
    sc = _make_run(runs, "scrutiny", record={
        "findings": [
            {"id": "F1", "severity": "minor", "title": "Polish copy", "claim": "small"},
            {"id": "F2", "severity": "major", "title": "Thin dataset", "claim": "only 50 rows"},
            {"id": "F3", "severity": "blocker", "title": "No offline cache",
             "claim": "fails without wifi", "action": "add SQLite cache"},
        ],
        "report": {"verdict": "reduce_scope"},
    })
    sessions.attach(s.id, "scrutiny", sc)
    fresh = graph.load_session_view(s.id, sessions, runs)
    assert fresh is not None
    assert [b.title for b in fresh.scrutiny_blockers] == ["No offline cache", "Thin dataset"]
    assert fresh.scrutiny_blockers[0].severity == "blocker"
    assert fresh.scrutiny_blockers[0].run_id == sc
    assert fresh.scrutiny_blockers[0].action == "add SQLite cache"

    # Once a newer rulebook makes scrutiny stale, stale blockers are cleared.
    rb = _make_run(runs, "rulebook", record={"rules": [], "criteria": [], "deadlines": []})
    sessions.attach(s.id, "rulebook", rb)
    stale_view = graph.load_session_view(s.id, sessions, runs)
    assert stale_view is not None and stale_view.scrutiny_blockers == []


def test_patch_session_profile_validates_repo_url_and_allows_blank_repo_target(tmp_path, monkeypatch):
    from test_forgemind import FakeModel

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    store = RunStore(tmp_path / "m.db")
    service = RunService(
        store,
        lambda: Context(env={"FORGEMIND_BACKUP_MODEL": "none"},
                        model_factory=lambda name: FakeModel()),
    )
    client = TestClient(create_app(service))

    # Reject non-GitHub repo_url on create.
    bad_create = client.post("/api/sessions", json={
        "name": "Bad", "project": "bad", "repo_url": "C:/Users/me/repo"
    })
    assert bad_create.status_code == 422

    created = client.post("/api/sessions", json={
        "name": "Profile Hack", "project": "prof", "idea": "Alert app"
    })
    assert created.status_code == 201
    sid = created.json()["session"]["id"]

    # Reject non-GitHub repo_url on PATCH.
    assert client.patch(f"/api/sessions/{sid}", json={"repo_url": "https://evil.example/r"}).status_code == 422

    # Valid PATCH persists profile fields.
    patched = client.patch(f"/api/sessions/{sid}", json={
        "members": 2,
        "hours": 15,
        "deadline": "Sat 18:00",
        "repo_url": "https://github.com/acme/prof",
    })
    assert patched.status_code == 200
    sess = patched.json()["session"]
    assert sess["members"] == 2 and sess["hours"] == 15
    assert sess["deadline"] == "Sat 18:00"
    assert sess["repo_url"] == "https://github.com/acme/prof"

    # Blank target on repository stage uses the saved session repo_url.
    captured = {}

    def fake_enqueue(run_id, spec, parsed):
        captured["target"] = parsed.target

    monkeypatch.setattr(service, "enqueue", fake_enqueue)
    res = client.post(f"/api/sessions/{sid}/run-stage", json={
        "stage": "repository", "inputs": {"question": "Where is main?"}
    })
    assert res.status_code == 202
    assert captured["target"] == "https://github.com/acme/prof"


def test_scrutiny_lines_prioritizes_blockers_and_never_drops_13th_blocker():
    findings = [
        {"id": f"technical-{i:02d}", "severity": "major", "title": f"Major issue {i}",
         "claim": f"major {i}", "action": "trim"}
        for i in range(1, 14)
    ] + [
        {"id": "feasibility-01", "severity": "blocker", "title": "Pre-written backend",
         "claim": "breaks R2", "action": "start fresh"},
        {"id": "product-02", "severity": "blocker", "title": "Paid Google Maps API",
         "claim": "breaks R4", "action": "use OSM"},
        {"id": "product-03", "severity": "blocker", "title": "Phone number scraping",
         "claim": "breaks R3", "action": "anonymize"},
    ]
    rec = {
        "findings": findings,
        "checks": [{"kind": "computation", "detail": "Demand exceeds 24h window", "verified": True}],
        "report": {"verdict": "reduce_scope", "summary": "Cut scope",
                   "top_risks": ["feasibility-01"], "changes": ["Drop ML model"]},
    }
    text = "\n".join(rules._scrutiny_lines("sc-1", rec))
    # Every blocker survives even with 13 major findings ahead of it.
    assert "feasibility-01: Pre-written backend" in text
    assert "product-02: Paid Google Maps API" in text
    assert "product-03: Phone number scraping" in text
    assert "Demand exceeds 24h window" in text
    assert "Top risks: feasibility-01" in text
    # Major overflow is capped and explicitly noted instead of silently dropped.
    assert "1 additional major finding(s) omitted" in text


def test_rulebook_lines_filters_verified_and_prioritizes_disqualifying():
    rule_list = [
        {"id": f"U{i}", "text": f"Unverified {i}", "disqualifying": False, "verified": False}
        for i in range(1, 11)
    ] + [
        {"id": f"N{i}", "text": f"Rule {i}", "disqualifying": False, "verified": True}
        for i in range(1, 14)
    ] + [
        {"id": "D1", "text": "No pre-written code", "disqualifying": True, "verified": True},
        {"id": "D2", "text": "No paid APIs", "disqualifying": True, "verified": True},
        {"id": "D3", "text": "No personal phone numbers", "disqualifying": True, "verified": True},
    ]
    rec = {"rules": rule_list, "criteria": [], "deadlines": [], "rule_checks": []}
    text = "\n".join(rules._rulebook_lines("rb-1", rec, checks=True))
    assert "D1 [disqualifying]: No pre-written code" in text
    assert "D2 [disqualifying]: No paid APIs" in text
    assert "D3 [disqualifying]: No personal phone numbers" in text
    assert "Unverified 1" not in text
    assert "1 additional non-disqualifying rule(s) omitted" in text


def test_plan_graph_receives_separate_constraints_and_capacity_in_design():
    from langchain_core.runnables import RunnableLambda
    from forgemind.execution.plan_graph import build_plan_graph, initial_state
    from forgemind.execution.tasks import DesignComponent, DesignDraft, PlanDraft, TaskDraft

    seen = []

    class CaptureModel:
        def with_structured_output(self, schema):
            def run(messages):
                seen.append((schema.__name__, str(messages)))
                if schema is DesignDraft:
                    return DesignDraft(
                        summary="Minimal OSM web routing app",
                        components=[DesignComponent(name="api", responsibility="route API")],
                        excluded_scope=["Custom flood image model", "Native mobile apps",
                                        "Government dashboard"],
                        constraints_applied=["R2", "R3", "R4", "feasibility-04"],
                    )
                return PlanDraft(tasks=[
                    TaskDraft(key="T1", title="Init fresh repo", acceptance="repo builds", hours=4),
                    TaskDraft(key="T2", title="Integrate OSM routing", acceptance="route returned", hours=8),
                ])
            return RunnableLambda(run)

    graph_app = build_plan_graph(CaptureModel())
    out = graph_app.invoke(initial_state(
        "FloodRoute Karachi MVP",
        capacity_hours=24,
        constraints="- R2 [disqualifying]: No pre-written code\n- [blocker] Drop image model",
        required_constraints=["rule R2 (breaks)", "feasibility-01 (blocker)"],
    ))
    design_msg = seen[0][1]
    tasks_msg = seen[1][1]
    assert "<constraints>" in design_msg and "No pre-written code" in design_msg
    assert "Team capacity: 24 person-hours." in design_msg
    assert "<constraints>" in tasks_msg and "Drop image model" in tasks_msg
    assert out["warnings"] == []
    assert out["design"].excluded_scope == [
        "Custom flood image model", "Native mobile apps", "Government dashboard"
    ]


def test_plan_check_warns_when_open_blockers_or_breaks_are_unaddressed():
    from forgemind.execution.tasks import DesignDraft, constraint_warnings

    design = DesignDraft(summary="Built everything anyway", excluded_scope=[], constraints_applied=[])
    warnings = constraint_warnings(design, ["rule R2 (breaks)", "technical-01 (blocker)"])
    assert len(warnings) == 1
    assert "2 upstream blocker/rule-break constraint(s)" in warnings[0]
    assert "excluded_scope" in warnings[0]


def test_concurrent_upstream_run_blocks_409_and_marks_plan_stale_when_finished_later(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing
    from test_forgemind import FakeModel

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    store = RunStore(tmp_path / "m.db")
    sessions = SessionStore(tmp_path / "m.db")
    service = RunService(
        store,
        lambda: Context(env={"FORGEMIND_BACKUP_MODEL": "none"},
                        model_factory=lambda name: FakeModel()),
    )
    client = TestClient(create_app(service))
    sid = client.post("/api/sessions", json={
        "name": "FloodRoute", "project": "flood", "idea": "Route ambulances",
        "members": 2, "hours": 12,
    }).json()["session"]["id"]

    # Attach an in-flight scrutiny run: plan MUST return 409 unless allow_in_flight=true.
    sc_id = store.create("scrutiny", {"project": "flood"}, "api")
    store.start(sc_id)
    sessions.attach(sid, "scrutiny", sc_id)
    blocked = client.post(f"/api/sessions/{sid}/run-stage", json={
        "stage": "plan", "inputs": {"goal": "Build FloodRoute MVP"},
    })
    assert blocked.status_code == 409
    assert "scrutiny" in blocked.json()["detail"] and sc_id in blocked.json()["detail"]

    # Simulate the exact live race: plan started at 18:40:11 without scrutiny,
    # then scrutiny (attached earlier!) finished at 18:40:30.
    pl_id = _make_run(store, "plan", project="flood", record={"tasks": []})
    sessions.attach(sid, "plan", pl_id, [])
    from forgemind.core.workflows import Outcome
    store.succeed(sc_id, Outcome(sc_id, "scrutiny", "Verdict: reduce_scope", "md", {
        "findings": [{"id": "F1", "severity": "blocker", "title": "Scope too large"}],
        "report": {"verdict": "reduce_scope"},
    }))
    with closing(sqlite3.connect(tmp_path / "m.db")) as conn, conn:
        conn.execute(
            "UPDATE runs SET created_at='2026-12-28T18:40:03+05:00', "
            "finished_at='2026-12-28T18:40:30+05:00' WHERE id=?", (sc_id,),
        )
        conn.execute(
            "UPDATE runs SET created_at='2026-12-28T18:40:11+05:00', "
            "finished_at='2026-12-28T18:40:20+05:00' WHERE id=?", (pl_id,),
        )

    view = graph.load_session_view(sid, sessions, store)
    assert view is not None
    stale_ids = [r.run_id for r in view.stale_runs]
    assert stale_ids == [pl_id]
    assert "finished after this run started" in view.stale_runs[0].stale_reason
