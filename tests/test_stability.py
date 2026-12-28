"""v0.4.1 hackathon-stability regression tests (no network, no API keys)."""

import sqlite3
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel

from forgemind import nodes
from forgemind.api.app import create_app
from forgemind.core.context import Context
from forgemind.core.models import FallbackModel, Pool
from forgemind.core.runs import RunService, RunStore
from forgemind.core.workflows import Outcome
from forgemind.execution.tasks import TaskStore
from forgemind.hackathon.store import SessionStore
from forgemind.memory.store import Store as MemoryStore


class _Answer(BaseModel):
    text: str


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))


def test_all_four_stores_enable_wal_and_busy_timeout(tmp_path):
    db = tmp_path / "nested" / "forgemind.db"
    RunStore(db)
    SessionStore(db)
    MemoryStore(db)
    TaskStore(db)
    conn = sqlite3.connect(db)
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
    finally:
        conn.close()
    assert mode == "wal"

    # TaskStore itself must have a busy_timeout configured too.
    ts = TaskStore(db)
    with ts._db() as c:
        assert c.execute("PRAGMA busy_timeout").fetchone()[0] >= 10_000


def test_create_and_attach_is_atomic_on_missing_session(tmp_path):
    db = tmp_path / "m.db"
    runs = RunStore(db)
    sessions = SessionStore(db)

    with pytest.raises(ValueError, match="no such session"):
        runs.create_and_attach("research", {"question": "q", "project": "p"},
                               "api", "ses-does-not-exist", "research", [])
    assert runs.recent(10) == []

    ses = sessions.create("Hack", "p")
    job = runs.create_and_attach("research", {"question": "q", "project": "p"},
                                 "api", ses.id, "research", [])
    assert runs.get(job)["status"] == "queued"
    assert [r.run_id for r in sessions.runs(ses.id)] == [job]


def test_sse_stream_sets_no_buffer_headers_and_handles_missing_run(tmp_path, monkeypatch):
    db = tmp_path / "m.db"
    monkeypatch.setenv("FORGEMIND_MEMORY", str(db))
    runs = RunStore(db)
    service = RunService(runs, lambda: Context(env={}))
    client = TestClient(create_app(service))

    job = runs.create("scrutiny", {"project": "p"}, "api")
    runs.start(job)
    runs.event(job, "intake", duration_ms=12)
    runs.succeed(job, Outcome(job, "scrutiny", "ok", "md", {}))

    resp = client.get(f"/api/runs/{job}/events")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"
    assert resp.headers.get("x-accel-buffering") == "no"
    assert '"duration_ms": 12' in resp.text
    assert "event: end" in resp.text
    service.shutdown(wait=True)


def test_none_output_and_transport_errors_fail_over_to_backup():
    def run_case(primary_behaviour):
        calls, events = [], []

        def factory(name):
            class _M:
                def with_structured_output(self, schema):
                    def reply(_):
                        calls.append(name)
                        if name == "a":
                            return primary_behaviour()
                        return _Answer(text="from-backup")
                    return RunnableLambda(reply)
            return _M()

        pool = Pool(factory, events.append)
        model = FallbackModel(["a", "b"], pool)
        out = nodes.ask(model, _Answer, "s", "u")
        return out.text, calls, events

    text, calls, events = run_case(lambda: None)
    assert text == "from-backup"
    assert calls == ["a", "a", "a", "b"]
    assert events == ["model unavailable: a"]

    text2, calls2, events2 = run_case(lambda: (_ for _ in ()).throw(httpx.ReadTimeout("timeout")))
    assert text2 == "from-backup"
    assert calls2 == ["a", "a", "a", "b"]
    assert events2 == ["model unavailable: a"]


def test_all_models_unavailable_error_is_not_mislabeled_perday():
    pool = Pool(lambda name: None, lambda msg: None)
    pool.down.update(["a", "b"])
    model = FallbackModel(["a", "b"], pool)
    with pytest.raises(RuntimeError, match="All models unavailable: a, b"):
        model.with_structured_output(_Answer).invoke([("human", "hi")])


def test_run_service_records_step_duration_ms(tmp_path):
    from forgemind.core import workflows

    def slow_step(inputs, ctx):
        ctx.emit("step-one")
        time.sleep(0.01)
        ctx.emit("step-two")
        return Outcome(ctx.run_id, "dur-test", "ok", "md", {})

    workflows.register("dur-test", "Duration test", workflows.Inputs)(slow_step)
    try:
        runs = RunStore(tmp_path / "m.db")
        service = RunService(runs, lambda: Context(env={}))
        job, _ = service.execute("dur-test", {})
    finally:
        del workflows.REGISTRY["dur-test"]

    ev = runs.events(job)
    assert [e["stage"] for e in ev] == ["step-one", "step-two"]
    assert all(isinstance(e["duration_ms"], int) and e["duration_ms"] >= 0 for e in ev)
