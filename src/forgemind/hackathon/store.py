"""SQLite session persistence in the same database as memory, tasks and runs."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.db import connect as db_connect
from .schemas import STAGES, AttachedRun, Session

_UNSET: Any = object()

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    project TEXT NOT NULL,
    idea TEXT NOT NULL DEFAULT '',
    members INTEGER,
    hours REAL,
    deadline TEXT NOT NULL DEFAULT '',
    repo_url TEXT NOT NULL DEFAULT '',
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

_PROFILE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("members", "INTEGER"),
    ("hours", "REAL"),
    ("deadline", "TEXT NOT NULL DEFAULT ''"),
    ("repo_url", "TEXT NOT NULL DEFAULT ''"),
)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _new_session_id() -> str:
    return f"ses-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"


def _validate_profile(members: int | None, hours: float | None) -> None:
    if members is not None and not (1 <= members <= 100):
        raise ValueError("members must be between 1 and 100")
    if hours is not None and not (0 < hours <= 1000):
        raise ValueError("hours must be greater than 0 and at most 1000")


class SessionStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        with closing(self._connect()) as db, db:
            db.executescript(SCHEMA)
            existing = {r["name"] for r in db.execute("PRAGMA table_info(sessions)")}
            for col, spec in _PROFILE_COLUMNS:
                if col not in existing:
                    db.execute(f"ALTER TABLE sessions ADD COLUMN {col} {spec}")

    def _connect(self):
        return db_connect(self.path)

    def _write(self, sql: str, args=()) -> None:
        with closing(self._connect()) as db, db:
            db.execute(sql, args)

    def _read(self, sql: str, args=()) -> list[dict]:
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute(sql, args)]

    def create(
        self,
        name: str,
        project: str,
        idea: str = "",
        *,
        members: int | None = None,
        hours: float | None = None,
        deadline: str = "",
        repo_url: str = "",
    ) -> Session:
        clean_name = name.strip()
        clean_project = project.strip().casefold()
        if not clean_name:
            raise ValueError("session name is required")
        if not clean_project:
            raise ValueError("session project is required")
        _validate_profile(members, hours)
        clean_idea = idea.strip()
        clean_deadline = deadline.strip()
        clean_repo_url = repo_url.strip()
        sid = _new_session_id()
        now = _now()
        self._write(
            "INSERT INTO sessions "
            "(id, name, project, idea, members, hours, deadline, repo_url, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sid,
                clean_name,
                clean_project,
                clean_idea,
                members,
                hours,
                clean_deadline,
                clean_repo_url,
                now,
            ),
        )
        return Session(
            id=sid,
            name=clean_name,
            project=clean_project,
            idea=clean_idea,
            members=members,
            hours=hours,
            deadline=clean_deadline,
            repo_url=clean_repo_url,
            created_at=now,
        )

    def update_profile(
        self,
        session_id: str,
        *,
        idea: Any = _UNSET,
        members: Any = _UNSET,
        hours: Any = _UNSET,
        deadline: Any = _UNSET,
        repo_url: Any = _UNSET,
    ) -> Session | None:
        current = self.get(session_id)
        if current is None:
            return None
        new_idea = current.idea if idea is _UNSET else str(idea or "").strip()
        new_members = current.members if members is _UNSET else members
        new_hours = current.hours if hours is _UNSET else hours
        new_deadline = current.deadline if deadline is _UNSET else str(deadline or "").strip()
        new_repo_url = current.repo_url if repo_url is _UNSET else str(repo_url or "").strip()
        _validate_profile(new_members, new_hours)
        self._write(
            "UPDATE sessions SET idea=?, members=?, hours=?, deadline=?, repo_url=? WHERE id=?",
            (new_idea, new_members, new_hours, new_deadline, new_repo_url, session_id),
        )
        return self.get(session_id)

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
