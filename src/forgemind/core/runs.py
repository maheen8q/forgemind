"""Run history in SQLite, and the one place a workflow is executed."""

import json
import logging
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .context import Context
from .db import connect as db_connect
from .workflows import Outcome, get, new_run_id

log = logging.getLogger("forgemind")
SECRET_NAMES = ("KEY", "TOKEN", "SECRET", "PASSWORD")

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    workflow TEXT NOT NULL,
    project TEXT,
    status TEXT NOT NULL,      -- queued | running | succeeded | failed | interrupted
    source TEXT NOT NULL,      -- cli | api
    created_at TEXT NOT NULL,
    finished_at TEXT,
    inputs TEXT NOT NULL,
    summary TEXT,
    error TEXT,
    markdown TEXT,
    record TEXT
);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    at TEXT NOT NULL,
    stage TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'stage',
    duration_ms INTEGER,
    payload TEXT
);
CREATE INDEX IF NOT EXISTS events_run ON events (run_id, seq);
"""
DONE = ("succeeded", "failed", "interrupted")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def redact(text: str, env) -> str:
    """Errors are stored and shown, so no configured secret may survive in them."""
    for name, value in env.items():
        if len(value) >= 8 and any(word in name.upper() for word in SECRET_NAMES):
            text = text.replace(value, "[redacted]")
    return text[:500]


class RunStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        with closing(self._connect()) as db, db:
            db.executescript(SCHEMA)
            cols = {r[1] for r in db.execute("PRAGMA table_info(events)").fetchall()}
            if "kind" not in cols:
                db.execute("ALTER TABLE events ADD COLUMN kind TEXT NOT NULL DEFAULT 'stage'")
            if "duration_ms" not in cols:
                db.execute("ALTER TABLE events ADD COLUMN duration_ms INTEGER")
            if "payload" not in cols:
                db.execute("ALTER TABLE events ADD COLUMN payload TEXT")

    def _connect(self, *, isolation_level: str | None = ""):
        return db_connect(self.path, isolation_level=isolation_level)

    def _write(self, sql: str, args=()) -> None:
        with closing(self._connect()) as db, db:
            db.execute(sql, args)

    def _read(self, sql: str, args=()) -> list[dict]:
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute(sql, args)]

    def create(self, workflow: str, inputs: dict, source: str) -> str:
        job = new_run_id()
        self._write(
            "INSERT INTO runs (id, workflow, project, status, source, created_at, inputs) "
            "VALUES (?, ?, ?, 'queued', ?, ?, ?)",
            (job, workflow, inputs.get("project"), source, _now(), json.dumps(inputs)))
        return job

    def start(self, job: str) -> None:
        self._write("UPDATE runs SET status='running' WHERE id=?", (job,))

    def event(self, job: str, stage: str, *, kind: str = "stage",
              duration_ms: int | None = None, payload: dict | None = None) -> None:
        raw_payload = json.dumps(payload) if payload is not None else None
        self._write(
            "INSERT INTO events (run_id, at, stage, kind, duration_ms, payload) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (job, _now(), stage, kind, duration_ms, raw_payload),
        )

    def succeed(self, job: str, outcome: Outcome) -> None:
        self._write(
            "UPDATE runs SET status='succeeded', finished_at=?, summary=?, markdown=?, "
            "record=? WHERE id=?",
            (_now(), outcome.summary, outcome.markdown, json.dumps(outcome.record), job))

    def fail(self, job: str, error: str, status: str = "failed") -> None:
        self._write("UPDATE runs SET status=?, finished_at=?, error=? WHERE id=?",
                    (status, _now(), error, job))

    def get(self, job: str) -> dict | None:
        rows = self._read("SELECT * FROM runs WHERE id=?", (job,))
        return rows[0] if rows else None

    def recent(self, limit: int = 50) -> list[dict]:
        return self._read(
            "SELECT id, workflow, project, status, source, created_at, finished_at, summary, "
            "error FROM runs ORDER BY created_at DESC, id DESC LIMIT ?", (limit,))

    def events(self, job: str, after: int = 0) -> list[dict]:
        rows = self._read(
            "SELECT seq, at, stage, kind, duration_ms, payload "
            "FROM events WHERE run_id=? AND seq>? ORDER BY seq",
            (job, after))
        for r in rows:
            if r.get("payload"):
                try:
                    r["payload"] = json.loads(r["payload"])
                except (TypeError, ValueError):
                    r["payload"] = None
        return rows

    def delete_queued(self, job: str) -> bool:
        """Delete a run that has not started yet (e.g., when session attachment fails)."""
        with closing(self._connect()) as db, db:
            cur = db.execute("DELETE FROM runs WHERE id=? AND status='queued'", (job,))
            return cur.rowcount > 0

    def create_and_attach(self, workflow: str, inputs: dict, source: str,
                          session_id: str, stage: str,
                          input_run_ids: list[str] | None = None) -> str:
        """Insert into `runs` and `session_runs` in one atomic BEGIN IMMEDIATE transaction."""
        job = new_run_id()
        now = _now()
        dedup_inputs = list(dict.fromkeys(input_run_ids or []))
        with closing(self._connect(isolation_level=None)) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if db.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone() is None:
                    raise ValueError(f"no such session {session_id}")
                db.execute(
                    "INSERT INTO runs (id, workflow, project, status, source, created_at, inputs) "
                    "VALUES (?, ?, ?, 'queued', ?, ?, ?)",
                    (job, workflow, inputs.get("project"), source, now, json.dumps(inputs)),
                )
                db.execute(
                    "INSERT INTO session_runs (session_id, stage, run_id, input_run_ids, attached_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (session_id, stage, job, json.dumps(dedup_inputs), now),
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return job

    def close_orphans(self) -> None:
        """API runs cut off by a restart can never finish."""
        for row in self._read("SELECT id FROM runs WHERE source='api' "
                              "AND status IN ('queued','running')"):
            self.fail(row["id"], "the server stopped during this run", "interrupted")


class RunService:
    def __init__(self, store: RunStore, context_factory=Context, workers: int = 1):
        self.store, self.context_factory = store, context_factory
        # One worker by default: free-tier quotas do not survive parallel runs.
        self.pool = ThreadPoolExecutor(max_workers=workers)

    def execute(self, workflow: str, raw: dict, source: str = "cli") -> tuple[str, Outcome]:
        """Validate, record and run in this thread. Errors are recorded, then raised."""
        spec = get(workflow)
        inputs = spec.inputs.model_validate(raw)
        job = self.store.create(workflow, inputs.model_dump(), source)
        return job, self._run(job, spec, inputs)

    def prepare(self, workflow: str, raw: dict):
        """Validate inputs and create a queued run record without starting execution."""
        spec = get(workflow)
        inputs = spec.inputs.model_validate(raw)
        job = self.store.create(workflow, inputs.model_dump(), "api")
        return job, spec, inputs

    def prepare_for_session(self, session_id: str, stage: str, raw: dict,
                            input_run_ids: list[str] | None = None):
        """Validate inputs and atomically create + attach a queued run to a session."""
        spec = get(stage)
        inputs = spec.inputs.model_validate(raw)
        job = self.store.create_and_attach(
            stage, inputs.model_dump(), "api", session_id, stage, input_run_ids,
        )
        return job, spec, inputs

    def enqueue(self, job: str, spec, inputs) -> None:
        """Schedule a previously prepared queued run on the worker pool."""
        self.pool.submit(self._background, job, spec, inputs)

    def submit(self, workflow: str, raw: dict) -> str:
        job, spec, inputs = self.prepare(workflow, raw)
        self.enqueue(job, spec, inputs)
        return job

    def shutdown(self, wait: bool = True) -> None:
        """Stop accepting new runs and optionally wait for in-flight workers."""
        self.pool.shutdown(wait=wait)

    def _background(self, job, spec, inputs) -> None:
        try:
            self._run(job, spec, inputs)
        except Exception:  # already recorded on the run
            log.exception("run %s failed", job)

    def _run(self, job, spec, inputs) -> Outcome:
        ctx = self.context_factory()
        ctx.run_id = job
        last_mark = [time.monotonic()]

        def _emit(stage: str) -> None:
            now_mark = time.monotonic()
            elapsed_ms = max(0, int((now_mark - last_mark[0]) * 1000))
            last_mark[0] = now_mark
            self.store.event(job, stage, duration_ms=elapsed_ms)

        ctx.emit = _emit
        if ctx.db_path is None:
            ctx.db_path = self.store.path
        self.store.start(job)
        try:
            outcome = spec.run(inputs, ctx)
        except BaseException as exc:
            status = "interrupted" if isinstance(exc, KeyboardInterrupt) else "failed"
            msg = redact(f"{type(exc).__name__}: {exc}", ctx.env)
            self.store.event(job, "error", kind="error", payload={"message": msg})
            self.store.fail(job, msg, status)
            raise
        calls = ctx.model_calls()
        if calls:
            outcome.record["model_calls"] = calls
            listed = ", ".join(f"{c['step']}={c['model']}" for c in calls)
            outcome.markdown += f"models by step: {listed}\n"
        self.store.succeed(job, outcome)
        return outcome
