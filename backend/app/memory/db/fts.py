"""SQLite FTS5 capability detection.

Only *detection* lives here. FTS5 indexes and BM25 retrieval are added by the retrieval
layer in a later migration. The probe runs in the connection's ``temp`` schema, so it
never creates objects in, or takes a write lock on, the durable memory database.
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass

from .errors import Fts5UnavailableError


@dataclass(frozen=True)
class Fts5Status:
    available: bool
    bm25_available: bool
    compile_option_present: bool
    sqlite_version: str
    detail: str


def _compile_option_present(conn: sqlite3.Connection) -> bool:
    try:
        return any(str(row[0]).upper() == "ENABLE_FTS5" for row in conn.execute("PRAGMA compile_options"))
    except sqlite3.Error:  # pragma: no cover - pragma unsupported
        return False


def _probe_fts5(conn: sqlite3.Connection) -> bool:
    """Create a temp FTS5 table, run a MATCH ranked by bm25(), then drop it.

    Returns whether ``bm25()`` produced a numeric score. Raises
    ``sqlite3.OperationalError`` when the fts5 module is missing.
    """
    table = f"fts5_probe_{uuid.uuid4().hex}"
    conn.execute(f'CREATE VIRTUAL TABLE temp."{table}" USING fts5(body)')
    try:
        conn.execute(f'INSERT INTO temp."{table}"(body) VALUES (?), (?)', ("collective memory probe", "unrelated"))
        row = conn.execute(
            f'SELECT bm25("{table}") FROM temp."{table}" WHERE "{table}" MATCH ? ORDER BY bm25("{table}") LIMIT 1',
            ("probe",),
        ).fetchone()
        return row is not None and isinstance(row[0], (int, float))
    finally:
        conn.execute(f'DROP TABLE IF EXISTS temp."{table}"')


def check_fts5(conn: sqlite3.Connection) -> Fts5Status:
    """Report whether FTS5 (and its bm25 ranking function) is usable on ``conn``."""
    version = sqlite3.sqlite_version
    compile_option = _compile_option_present(conn)
    try:
        bm25_ok = _probe_fts5(conn)
    except sqlite3.OperationalError as exc:
        return Fts5Status(
            available=False,
            bm25_available=False,
            compile_option_present=compile_option,
            sqlite_version=version,
            detail=f"FTS5 probe failed: {str(exc)[:160]}",
        )
    return Fts5Status(
        available=True,
        bm25_available=bm25_ok,
        compile_option_present=compile_option,
        sqlite_version=version,
        detail="FTS5 virtual tables and bm25() ranking are available."
        if bm25_ok
        else "FTS5 is available but bm25() did not return a score.",
    )


def require_fts5(conn: sqlite3.Connection) -> Fts5Status:
    """Like ``check_fts5`` but raise ``Fts5UnavailableError`` if FTS5/bm25 is unusable."""
    status = check_fts5(conn)
    if not (status.available and status.bm25_available):
        raise Fts5UnavailableError(
            f"SQLite {status.sqlite_version} does not provide usable FTS5/bm25 support. {status.detail}"[:1000]
        )
    return status


__all__ = ["Fts5Status", "check_fts5", "require_fts5"]
