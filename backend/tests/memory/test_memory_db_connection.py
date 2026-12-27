"""Connection pragmas, transactions (commit/rollback/savepoints) and error translation."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from backend.app.memory.db import (
    MemoryDatabase,
    MemoryDatabaseBusyError,
    MemoryDatabaseSettings,
    MemoryIntegrityError,
    MemoryStorageError,
    sqlite_version_supported,
    transaction,
    translate_sqlite_error,
)
from backend.app.ports.base import PortConflictError, PortUnavailableError


def _scratch_table(db: MemoryDatabase) -> None:
    with db.connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS scratch (id INTEGER PRIMARY KEY, value TEXT NOT NULL UNIQUE) STRICT")


def _values(db: MemoryDatabase) -> list[str]:
    with db.connection() as conn:
        return [row["value"] for row in conn.execute("SELECT value FROM scratch ORDER BY id")]


# ------------------------------------------------------------------ pragmas
def test_connection_pragmas_are_enforced(raw_db: MemoryDatabase) -> None:
    conn = raw_db.connect()
    try:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 2000
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
        assert conn.execute("PRAGMA trusted_schema").fetchone()[0] == 0
        assert conn.isolation_level is None
        assert conn.row_factory is sqlite3.Row
    finally:
        conn.close()


def test_connect_creates_parent_directories(tmp_path: Path) -> None:
    path = tmp_path / "a" / "b" / "c" / "mem.sqlite3"
    db = MemoryDatabase(MemoryDatabaseSettings(path=path))
    with db.connection():
        pass
    assert path.exists()


def test_status_reports_configuration(memory_db: MemoryDatabase) -> None:
    status = memory_db.status()
    assert status.journal_mode == "wal"
    assert status.foreign_keys is True
    assert status.busy_timeout_ms == 2000
    assert status.schema_up_to_date
    assert status.path == memory_db.path


def test_sqlite_version_gate() -> None:
    assert sqlite_version_supported()
    assert sqlite_version_supported((3, 38, 0))
    assert not sqlite_version_supported((3, 37, 2))


def test_old_sqlite_is_refused(raw_db: MemoryDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.memory.db import connection as connection_module

    monkeypatch.setattr(connection_module, "sqlite_version_supported", lambda: False)
    with pytest.raises(MemoryStorageError):
        raw_db.connect()


# ------------------------------------------------------------- transactions
def test_transaction_commits(raw_db: MemoryDatabase) -> None:
    _scratch_table(raw_db)
    with raw_db.transaction() as conn:
        conn.execute("INSERT INTO scratch(value) VALUES ('a')")
        assert conn.in_transaction
    assert _values(raw_db) == ["a"]


def test_transaction_rolls_back_on_exception(raw_db: MemoryDatabase) -> None:
    _scratch_table(raw_db)
    with pytest.raises(RuntimeError):
        with raw_db.transaction() as conn:
            conn.execute("INSERT INTO scratch(value) VALUES ('a')")
            raise RuntimeError("boom")
    assert _values(raw_db) == []


def test_transaction_rolls_back_and_translates_integrity_error(raw_db: MemoryDatabase) -> None:
    _scratch_table(raw_db)
    with pytest.raises(MemoryIntegrityError) as info:
        with raw_db.transaction() as conn:
            conn.execute("INSERT INTO scratch(value) VALUES ('a')")
            conn.execute("INSERT INTO scratch(value) VALUES ('a')")
    assert isinstance(info.value, PortConflictError)
    assert "UNIQUE" in info.value.message
    assert _values(raw_db) == []


def test_nested_transaction_uses_savepoint(raw_db: MemoryDatabase) -> None:
    _scratch_table(raw_db)
    with raw_db.transaction() as conn:
        conn.execute("INSERT INTO scratch(value) VALUES ('outer')")
        with pytest.raises(ValueError):
            with transaction(conn):
                conn.execute("INSERT INTO scratch(value) VALUES ('inner')")
                raise ValueError("inner failure")
        assert conn.in_transaction  # outer transaction survives the inner rollback
        with transaction(conn):
            conn.execute("INSERT INTO scratch(value) VALUES ('inner-ok')")
    assert _values(raw_db) == ["outer", "inner-ok"]


def test_outer_failure_discards_released_savepoint(raw_db: MemoryDatabase) -> None:
    _scratch_table(raw_db)
    with pytest.raises(RuntimeError):
        with raw_db.transaction() as conn:
            with transaction(conn):
                conn.execute("INSERT INTO scratch(value) VALUES ('inner')")
            raise RuntimeError("outer failure")
    assert _values(raw_db) == []


def test_failed_commit_rolls_back(memory_db: MemoryDatabase) -> None:
    """A deferred FK violation surfaces at COMMIT; the transaction must not stay open."""
    conn = memory_db.connect()
    try:
        with pytest.raises(sqlite3.IntegrityError):
            with transaction(conn):
                conn.execute(
                    "INSERT INTO lessons(lesson_id, current_version, created_at, updated_at) VALUES "
                    "('lesson_orphan', 1, '2026-12-24T10:00:00.000000Z', '2026-12-24T10:00:00.000000Z')"
                )
        assert not conn.in_transaction
        assert conn.execute("SELECT COUNT(*) FROM lessons").fetchone()[0] == 0
    finally:
        conn.close()


def test_transaction_requires_autocommit_connection(tmp_path: Path) -> None:
    conn = sqlite3.connect(tmp_path / "legacy.db")  # default isolation_level=""
    try:
        with pytest.raises(RuntimeError):
            with transaction(conn):
                pass
    finally:
        conn.close()


def test_transaction_rejects_unknown_mode(raw_db: MemoryDatabase) -> None:
    with raw_db.connection() as conn:
        with pytest.raises(ValueError):
            with transaction(conn, mode="SERIALIZABLE"):  # type: ignore[arg-type]
                pass


# -------------------------------------------------------- concurrency (WAL)
def test_wal_readers_are_not_blocked_by_writer(raw_db: MemoryDatabase) -> None:
    _scratch_table(raw_db)
    with raw_db.transaction() as writer:
        writer.execute("INSERT INTO scratch(value) VALUES ('pending')")
        # A separate connection can read the last committed snapshot meanwhile.
        assert _values(raw_db) == []
    assert _values(raw_db) == ["pending"]


def test_busy_database_raises_retryable_error(db_path: Path) -> None:
    db = MemoryDatabase(MemoryDatabaseSettings(path=db_path, busy_timeout_ms=50))
    _scratch_table(db)
    holder = db.connect()
    try:
        holder.execute("BEGIN IMMEDIATE")
        with pytest.raises(MemoryDatabaseBusyError) as info:
            with db.transaction() as conn:
                conn.execute("INSERT INTO scratch(value) VALUES ('blocked')")
        assert isinstance(info.value, PortUnavailableError)
        assert info.value.retryable is True
        assert info.value.code.value == "MEMORY_DEPENDENCY_UNAVAILABLE"
    finally:
        holder.execute("ROLLBACK")
        holder.close()


# --------------------------------------------------------- error translation
def test_translate_generic_operational_error_is_sanitised() -> None:
    err = translate_sqlite_error(sqlite3.OperationalError("no such table: secret_internal_table"))
    assert isinstance(err, MemoryStorageError)
    assert "secret_internal_table" not in err.message
    assert err.retryable is False


def test_connection_context_translates_errors(raw_db: MemoryDatabase) -> None:
    with pytest.raises(MemoryStorageError):
        with raw_db.connection() as conn:
            conn.execute("SELECT * FROM table_that_does_not_exist")
