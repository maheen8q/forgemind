"""SQLite storage and retrieval. No LLM here."""

import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

PROFILE_KINDS = ("preference", "learning")  # about you: shared by all projects
PROJECT_KINDS = ("decision", "problem", "lesson", "milestone", "discovery")
KINDS = PROFILE_KINDS + PROJECT_KINDS
LIMIT = 12  # most entries given to a model in one run

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT,               -- NULL means profile
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    origin TEXT NOT NULL,       -- 'you' or the run it was proposed from
    status TEXT NOT NULL,       -- proposed | active | superseded
    created_at TEXT NOT NULL,
    superseded_by INTEGER
)"""


class Entry(BaseModel):
    id: int
    project: str | None
    kind: str
    text: str
    origin: str
    status: str
    created_at: str
    superseded_by: int | None


def default_path() -> Path:
    return Path(os.getenv("FORGEMIND_MEMORY") or "forgemind.db")


def _name(project: str | None) -> str | None:
    return project.strip().casefold() or None if project else None


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        with self._db() as db, db:
            db.execute(SCHEMA)

    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return closing(db)  # close promptly: Windows locks open files

    def _rows(self, sql: str, args=()) -> list[Entry]:
        with self._db() as db:
            return [Entry(**dict(r)) for r in db.execute(sql, args)]

    def get(self, entry_id: int) -> Entry:
        rows = self._rows("SELECT * FROM entries WHERE id = ?", (entry_id,))
        if not rows:
            raise ValueError(f"no entry {entry_id}")
        return rows[0]

    def add(self, text: str, kind: str, project: str | None = None, *,
            origin: str = "you", status: str = "active", supersedes: int | None = None) -> int:
        text = " ".join(text.split())
        if not text:
            raise ValueError("empty text")
        if kind not in KINDS:
            raise ValueError(f"kind must be one of: {', '.join(KINDS)}")
        project = None if kind in PROFILE_KINDS else _name(project)
        if kind in PROJECT_KINDS and not project:
            raise ValueError(f"a {kind} needs a project")
        if supersedes is not None:
            old = self.get(supersedes)
            if old.status != "active" or old.project != project:
                raise ValueError(f"entry {supersedes} is not an active entry in this project")
        with self._db() as db, db:
            new = db.execute(
                "INSERT INTO entries (project, kind, text, origin, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (project, kind, text, origin, status,
                 datetime.now().astimezone().isoformat(timespec="seconds")),
            ).lastrowid
            if supersedes is not None:
                db.execute("UPDATE entries SET status='superseded', superseded_by=? WHERE id=?",
                           (new, supersedes))
        return new

    def add_proposed_unique(self, texts: list[str], kind: str, project: str | None,
                            origin: str) -> list[int]:
        """Atomically insert proposed entries that do not already exist for this project."""
        if kind not in KINDS:
            raise ValueError(f"kind must be one of: {', '.join(KINDS)}")
        norm_project = None if kind in PROFILE_KINDS else _name(project)
        if kind in PROJECT_KINDS and not norm_project:
            raise ValueError(f"a {kind} needs a project")
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        added: list[int] = []
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                rows = (
                    db.execute("SELECT text FROM entries WHERE project = ?", (norm_project,))
                    if norm_project is not None
                    else db.execute("SELECT text FROM entries WHERE project IS NULL")
                )
                seen = {r[0] for r in rows}
                for raw in texts:
                    text = " ".join(raw.split())
                    if not text or text in seen:
                        continue
                    cur = db.execute(
                        "INSERT INTO entries (project, kind, text, origin, status, created_at) "
                        "VALUES (?, ?, ?, ?, 'proposed', ?)",
                        (norm_project, kind, text, origin, now),
                    )
                    added.append(cur.lastrowid)
                    seen.add(text)
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return added

    def approve(self, entry_id: int) -> None:
        if self.get(entry_id).status != "proposed":
            raise ValueError(f"entry {entry_id} is not waiting for approval")
        with self._db() as db, db:
            db.execute("UPDATE entries SET status='active' WHERE id=?", (entry_id,))

    def forget(self, entry_id: int) -> None:
        """Really deletes. Also used to reject a proposal."""
        self.get(entry_id)
        with self._db() as db, db:
            db.execute("DELETE FROM entries WHERE id=?", (entry_id,))

    def entries(self, project: str | None = None, *, history: bool = False) -> list[Entry]:
        sql, args = "SELECT * FROM entries WHERE 1=1", []
        if project:
            sql, args = sql + " AND (project = ? OR project IS NULL)", [_name(project)]
        if not history:
            sql += " AND status != 'superseded'"
        return self._rows(sql + " ORDER BY id", args)

    def relevant(self, query: str, project: str | None, limit: int = LIMIT) -> list[Entry]:
        """Active entries of this project plus your profile. Other projects never appear.

        If they all fit they are all returned; otherwise full-text rank decides.
        """
        found = self._rows(
            "SELECT * FROM entries WHERE status='active' AND (project IS NULL OR project = ?) "
            "ORDER BY id", (_name(project),))
        if len(found) <= limit:
            return found
        profile = [e for e in found if e.project is None][-limit // 3:]
        rest = [e for e in found if e.project is not None]
        words = list(dict.fromkeys(re.findall(r"\w{3,}", query.casefold())))[:200]
        ranked: list[int] = []
        if words:
            with closing(sqlite3.connect(":memory:")) as index:
                index.execute("CREATE VIRTUAL TABLE t USING fts5(text, tokenize='porter')")
                index.executemany("INSERT INTO t(rowid, text) VALUES (?, ?)",
                                  [(e.id, e.text) for e in rest])
                match = " OR ".join(f'"{w}"' for w in words)
                ranked = [r[0] for r in index.execute(
                    "SELECT rowid FROM t WHERE t MATCH ? ORDER BY bm25(t)", (match,))]
        by_id = {e.id: e for e in rest}
        return profile + [by_id[i] for i in ranked[: limit - len(profile)]]


def context_block(entries: list[Entry]) -> str:
    if not entries:
        return ""
    lines = [f"- [M{e.id}] {e.kind}, {e.created_at[:10]}: {e.text}" for e in entries]
    return "Notes from project memory, approved by the user:\n" + "\n".join(lines)
