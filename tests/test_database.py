from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from ibkr_trader.database.audit import AuditStore


def test_record_and_read_back(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "sub" / "a.sqlite3")
    store.initialize()
    store.record("startup", "hello", {"k": 1})
    assert store.recent() == [(store.recent()[0][0], "startup", "hello")]


def test_audit_log_is_append_only(tmp_path: Path) -> None:
    path = tmp_path / "a.sqlite3"
    store = AuditStore(path)
    store.initialize()
    store.record("c", "m")
    with closing(sqlite3.connect(path)) as conn:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("DELETE FROM audit_events")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("UPDATE audit_events SET message = 'x'")


def test_initialize_is_idempotent(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "a.sqlite3")
    store.initialize()
    store.initialize()
