"""Append-only audit log in SQLite.

Records safety-relevant events (startup, mode, kill switch, risk decisions).
Callers must not pass secrets in `payload`; values are stored verbatim.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from ibkr_trader.core.models import utc_now

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc       TEXT    NOT NULL,
    category     TEXT    NOT NULL,
    message      TEXT    NOT NULL,
    payload_json TEXT    NOT NULL
);
CREATE TRIGGER IF NOT EXISTS audit_events_no_update
BEFORE UPDATE ON audit_events BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
BEFORE DELETE ON audit_events BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""


AUDIT_DB_FILENAME = "trader.sqlite3"


def audit_path(data_dir: Path) -> Path:
    return data_dir / AUDIT_DB_FILENAME


class AuditStore:
    def __init__(self, db_path: Path) -> None:
        self._path = db_path

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path)

    def initialize(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.executescript(_SCHEMA)

    def record(self, category: str, message: str, payload: dict[str, Any] | None = None) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO audit_events (ts_utc, category, message, payload_json) "
                "VALUES (?, ?, ?, ?)",
                (utc_now().isoformat(), category, message,
                 json.dumps(payload or {}, default=str)),
            )

    def count(self, category: str, message: str | None = None) -> int:
        """Number of events in `category` (and with `message`, if given). 0 if no DB."""
        if not self._path.exists():
            return 0
        query = "SELECT COUNT(*) FROM audit_events WHERE category = ?"
        params: tuple[str, ...] = (category,)
        if message is not None:
            query += " AND message = ?"
            params = (category, message)
        with closing(self._connect()) as conn:
            row = conn.execute(query, params).fetchone()
        return int(row[0])

    def recent(self, limit: int = 50) -> list[tuple[str, str, str]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT ts_utc, category, message FROM audit_events ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [(str(r[0]), str(r[1]), str(r[2])) for r in rows]
