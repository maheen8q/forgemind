"""SQLite session persistence in the same database as memory, tasks and runs."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

from ..core.db import connect as db_connect
from .schemas import STAGES, AttachedRun, Session

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    project TEXT NOT NULL,
    idea TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS session_runs (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    run_id TEXT NOT NULL,
    input_run_ids TEXT NOT NULL DEFAULT '[]',
    attached_at TEXT NOT NULL,
    UNIQUE(session_id, run_id)
);
CREATE INDEX IF NOT EXISTS session_runs_sid ON session_runs (session_id, seq);
"""


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _new_session_id() -> str:
    return f"ses-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"


class SessionStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        with closing(self._connect()) as db:
            db.executescript(SCHEMA)

    def _connect(self):
        return db_connect(self.path)

    def _write(self, sql: str, args=()) -> None:
        with closing(self._connect()) as db, db:
            db.execute(sql, args)

    def _read(self, sql: str, args=()) -> list[dict]:
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute(sql, args)]

    def create(self, name: str, project: str, idea: str = "") -> Session:
        clean_name = name.strip()
        clean_project = project.strip().casefold()
        if not clean_name:
            raise ValueError("session name is required")
        if not clean_project:
            raise ValueError("session project is required")
        sid = _new_session_id()
        now = _now()
        self._write(
            "INSERT INTO sessions (id, name, project, idea, created_at) VALUES (?, ?, ?, ?, ?)",
            (sid, clean_name, clean_project, idea.strip(), now),
        )
        return Session(id=sid, name=clean_name, project=clean_project,
                       idea=idea.strip(), created_at=now)

    def get(self, session_id: str) -> Session | None:
        rows = self._read("SELECT * FROM sessions WHERE id=?", (session_id,))
        return Session(**rows[0]) if rows else None

    def list(self, limit: int = 50) -> list[Session]:
        rows = self._read(
            "SELECT * FROM sessions ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
        )
        return [Session(**r) for r in rows]

    def attach(self, session_id: str, stage: str, run_id: str,
               input_run_ids: list[str] | None = None) -> None:
        if stage not in STAGES:
            raise ValueError(f"unknown stage {stage!r}; expected one of: {', '.join(STAGES)}")
        if self.get(session_id) is None:
            raise ValueError(f"no such session {session_id}")
        inputs = list(dict.fromkeys(input_run_ids or []))
        try:
            self._write(
                "INSERT INTO session_runs (session_id, stage, run_id, input_run_ids, attached_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (session_id, stage, run_id, json.dumps(inputs), _now()),
            )
        except sqlite3.IntegrityError:
            raise ValueError(f"run {run_id} is already attached to session {session_id}") from None

    def detach(self, session_id: str, run_id: str) -> None:
        self._write(
            "DELETE FROM session_runs WHERE session_id=? AND run_id=?",
            (session_id, run_id),
        )

    def runs(self, session_id: str) -> list[AttachedRun]:
        rows = self._read(
            "SELECT seq, session_id, stage, run_id, input_run_ids, attached_at "
            "FROM session_runs WHERE session_id=? ORDER BY seq",
            (session_id,),
        )
        result: list[AttachedRun] = []
        for r in rows:
            try:
                in_ids = json.loads(r["input_run_ids"] or "[]")
            except ValueError:
                in_ids = []
            result.append(AttachedRun(
                seq=r["seq"],
                session_id=r["session_id"],
                stage=r["stage"],
                run_id=r["run_id"],
                input_run_ids=in_ids if isinstance(in_ids, list) else [],
                attached_at=r["attached_at"],
            ))
        return result
