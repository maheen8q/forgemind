"""Shared SQLite connection helper: WAL mode, busy_timeout, safe parent dirs."""

import sqlite3
from pathlib import Path

SQLITE_TIMEOUT_SECONDS = 10
BUSY_TIMEOUT_MS = 10_000


def connect(path: Path | str, *, row_factory: bool = True,
            isolation_level: str | None = "") -> sqlite3.Connection:
    """Open SQLite with WAL mode and busy_timeout so concurrent API/SSE/CLI reads stay safe."""
    raw = str(path)
    is_memory = raw == ":memory:"
    if not is_memory:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(raw, timeout=SQLITE_TIMEOUT_SECONDS, isolation_level=isolation_level)
    if row_factory:
        db.row_factory = sqlite3.Row
    db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    if not is_memory:
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.OperationalError:
            # Some network/readonly filesystems refuse WAL; busy_timeout still protects callers.
            pass
    return db
