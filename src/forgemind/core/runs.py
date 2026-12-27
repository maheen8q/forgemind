"""Run history in SQLite, and the one place a workflow is executed."""

import json
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .context import Context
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
    stage TEXT NOT NULL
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
        with closing(self._connect()) as db:
            db.executescript(SCHEMA)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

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

    def event(self, job: str, stage: str) -> None:
        self._write("INSERT INTO events (run_id, at, stage) VALUES (?, ?, ?)",
                    (job, _now(), stage))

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
        return self._read(
            "SELECT seq, at, stage FROM events WHERE run_id=? AND seq>? ORDER BY seq",
            (job, after))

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

    def submit(self, workflow: str, raw: dict) -> str:
        spec = get(workflow)
        inputs = spec.inputs.model_validate(raw)
        job = self.store.create(workflow, inputs.model_dump(), "api")
        self.pool.submit(self._background, job, spec, inputs)
        return job

    def _background(self, job, spec, inputs) -> None:
        try:
            self._run(job, spec, inputs)
        except Exception:  # already recorded on the run
            log.exception("run %s failed", job)

    def _run(self, job, spec, inputs) -> Outcome:
        ctx = self.context_factory()
        ctx.run_id = job
        ctx.emit = lambda stage: self.store.event(job, stage)
        self.store.start(job)
        try:
            outcome = spec.run(inputs, ctx)
        except BaseException as exc:
            status = "interrupted" if isinstance(exc, KeyboardInterrupt) else "failed"
            self.store.fail(job, redact(f"{type(exc).__name__}: {exc}", ctx.env), status)
            raise
        calls = ctx.model_calls()
        if calls:
            outcome.record["model_calls"] = calls
            listed = ", ".join(f"{c['step']}={c['model']}" for c in calls)
            outcome.markdown += f"models by step: {listed}\n"
        self.store.succeed(job, outcome)
        return outcome
