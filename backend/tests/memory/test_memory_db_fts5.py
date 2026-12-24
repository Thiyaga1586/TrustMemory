"""FTS5 availability detection."""

from __future__ import annotations

import sqlite3

import pytest

from backend.app.memory.db import (
    Fts5UnavailableError,
    MemoryDatabase,
    MemoryDatabaseSettings,
    check_fts5,
    require_fts5,
)
from backend.app.memory.db import fts as fts_module
from backend.app.ports.base import PortUnavailableError


def _missing_module(conn: sqlite3.Connection) -> bool:
    raise sqlite3.OperationalError("no such module: fts5")


def test_fts5_is_available_with_bm25(conn: sqlite3.Connection) -> None:
    status = check_fts5(conn)
    assert status.available is True
    assert status.bm25_available is True
    assert status.sqlite_version == sqlite3.sqlite_version
    assert require_fts5(conn) == status


def test_probe_leaves_no_objects_behind(conn: sqlite3.Connection) -> None:
    before = conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
    check_fts5(conn)
    check_fts5(conn)
    assert conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == before
    assert conn.execute("SELECT COUNT(*) FROM sqlite_temp_master").fetchone()[0] == 0


def test_initialize_reports_fts5(memory_db: MemoryDatabase) -> None:
    assert memory_db.status().fts5.available is True


def test_missing_fts5_is_reported(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fts_module, "_probe_fts5", _missing_module)
    status = check_fts5(conn)
    assert status.available is False and status.bm25_available is False
    assert "no such module" in status.detail
    with pytest.raises(Fts5UnavailableError) as info:
        require_fts5(conn)
    assert isinstance(info.value, PortUnavailableError)
    assert info.value.retryable is False


def test_initialize_fails_closed_without_fts5(raw_db: MemoryDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fts_module, "_probe_fts5", _missing_module)
    with pytest.raises(Fts5UnavailableError):
        raw_db.initialize()


def test_initialize_can_skip_fts5_requirement(db_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fts_module, "_probe_fts5", _missing_module)
    db = MemoryDatabase(MemoryDatabaseSettings(path=db_path, require_fts5=False))
    status = db.initialize()
    assert status.schema_up_to_date
    assert status.fts5.available is False
