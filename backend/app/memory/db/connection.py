"""SQLite connection management for collective memory (stdlib ``sqlite3`` only).

Every connection is configured identically:

- ``isolation_level=None``: no implicit transactions; see ``transactions.transaction``.
- ``PRAGMA foreign_keys = ON`` (verified, because SQLite silently ignores it inside a
  transaction or when compiled without FK support).
- ``PRAGMA journal_mode = WAL`` (verified) for concurrent readers during writes.
- ``PRAGMA busy_timeout`` from settings, plus ``synchronous`` and ``trusted_schema = OFF``.

A fresh connection is opened per unit of work. Member 1 route handlers are sync and run
in FastAPI's threadpool, so per-operation connections avoid sharing a connection across
threads while WAL keeps readers and the single writer from blocking each other.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from .errors import MemoryConfigurationError, MemoryStorageError, translate_sqlite_error
from .fts import Fts5Status, check_fts5, require_fts5
from .schema import LATEST_SCHEMA_VERSION, apply_migrations, current_schema_version
from .settings import MemoryDatabaseSettings
from .transactions import TransactionMode, transaction

#: STRICT tables need 3.37; built-in JSON functions (used in CHECKs) need 3.38.
MIN_SQLITE_VERSION: tuple[int, int, int] = (3, 38, 0)


def sqlite_version_supported(version: tuple[int, ...] | None = None) -> bool:
    current = version if version is not None else sqlite3.sqlite_version_info
    return tuple(current) >= MIN_SQLITE_VERSION


def _pragma_value(conn: sqlite3.Connection, name: str) -> object:
    row = conn.execute(f"PRAGMA {name}").fetchone()
    return row[0] if row is not None else None


def configure_connection(conn: sqlite3.Connection, settings: MemoryDatabaseSettings) -> sqlite3.Connection:
    """Apply and verify the required pragmas on a new connection."""
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {int(settings.busy_timeout_ms)}")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA trusted_schema = OFF")
    mode = str(_pragma_value(conn, "journal_mode = WAL") or "").lower()
    if mode != "wal":
        raise MemoryStorageError(f"Memory database could not enable WAL journal mode (got '{mode[:16]}').")
    conn.execute(f"PRAGMA synchronous = {settings.synchronous}")
    if int(_pragma_value(conn, "foreign_keys") or 0) != 1:
        raise MemoryStorageError("Memory database could not enable foreign key enforcement.")
    return conn


@dataclass(frozen=True)
class DatabaseStatus:
    path: str
    sqlite_version: str
    schema_version: int
    latest_schema_version: int
    journal_mode: str
    foreign_keys: bool
    busy_timeout_ms: int
    fts5: Fts5Status

    @property
    def schema_up_to_date(self) -> bool:
        return self.schema_version == self.latest_schema_version


class MemoryDatabase:
    """Entry point to the collective-memory SQLite database."""

    def __init__(self, settings: MemoryDatabaseSettings | None = None) -> None:
        self.settings = settings or MemoryDatabaseSettings.from_env()

    @property
    def path(self) -> str:
        return str(self.settings.path)

    # ------------------------------------------------------------ connections
    def connect(self) -> sqlite3.Connection:
        """Open a configured connection. The caller owns it and must close it."""
        if not sqlite_version_supported():
            raise MemoryConfigurationError(
                f"SQLite {sqlite3.sqlite_version} is too old for collective memory; "
                f"{'.'.join(map(str, MIN_SQLITE_VERSION))} or newer is required."
            )
        try:
            self.settings.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise MemoryConfigurationError("Memory database directory could not be created.") from None
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(
                self.settings.path,
                timeout=self.settings.busy_timeout_ms / 1000.0,
                isolation_level=None,
                check_same_thread=True,
            )
            return configure_connection(conn, self.settings)
        except sqlite3.Error as exc:
            if conn is not None:
                conn.close()
            raise translate_sqlite_error(exc) from exc
        except BaseException:
            if conn is not None:
                conn.close()
            raise

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """A configured connection closed on exit; sqlite3 errors become PortErrors.

        Statements run in autocommit mode unless wrapped in ``transaction(conn)``.
        """
        conn = self.connect()
        try:
            yield conn
        except sqlite3.Error as exc:
            raise translate_sqlite_error(exc) from exc
        finally:
            conn.close()

    @contextmanager
    def transaction(self, *, mode: TransactionMode = "IMMEDIATE") -> Iterator[sqlite3.Connection]:
        """Open a connection and run the block in one transaction (commit or rollback)."""
        with self.connection() as conn:
            with transaction(conn, mode=mode):
                yield conn

    # ----------------------------------------------------------- lifecycle
    def initialize(self) -> DatabaseStatus:
        """Create the database if needed, apply migrations and check FTS5."""
        with self.connection() as conn:
            # FTS5 is checked first: migration 2 creates the FTS5 lesson search index.
            if self.settings.require_fts5:
                require_fts5(conn)
            apply_migrations(conn)
            return self._status(conn)

    def status(self) -> DatabaseStatus:
        with self.connection() as conn:
            return self._status(conn)

    def _status(self, conn: sqlite3.Connection) -> DatabaseStatus:
        return DatabaseStatus(
            path=self.path,
            sqlite_version=sqlite3.sqlite_version,
            schema_version=current_schema_version(conn),
            latest_schema_version=LATEST_SCHEMA_VERSION,
            journal_mode=str(_pragma_value(conn, "journal_mode")).lower(),
            foreign_keys=int(_pragma_value(conn, "foreign_keys") or 0) == 1,
            busy_timeout_ms=int(_pragma_value(conn, "busy_timeout") or 0),
            fts5=check_fts5(conn),
        )


__all__ = [
    "DatabaseStatus",
    "MIN_SQLITE_VERSION",
    "MemoryDatabase",
    "configure_connection",
    "sqlite_version_supported",
]
