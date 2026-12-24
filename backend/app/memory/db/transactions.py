"""Explicit transaction handling for autocommit-mode sqlite3 connections.

Connections are opened with ``isolation_level=None`` so Python never issues implicit
BEGIN/COMMIT statements; this module is the single place transactions start and end.

- Outermost scope: ``BEGIN IMMEDIATE`` (default) takes the write lock up front, which
  avoids deadlock-style ``SQLITE_BUSY`` upgrades under WAL. ``COMMIT`` on success,
  ``ROLLBACK`` on any exception (including a failed COMMIT, e.g. a deferred FK error).
- Nested scope: a uniquely named ``SAVEPOINT`` so an inner failure only undoes the
  inner work while the outer transaction can continue.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

TransactionMode = Literal["DEFERRED", "IMMEDIATE", "EXCLUSIVE"]
_MODES: frozenset[str] = frozenset({"DEFERRED", "IMMEDIATE", "EXCLUSIVE"})


def _rollback_quietly(conn: sqlite3.Connection) -> None:
    if conn.in_transaction:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:  # pragma: no cover - connection already unusable
            pass


@contextmanager
def transaction(conn: sqlite3.Connection, *, mode: TransactionMode = "IMMEDIATE") -> Iterator[sqlite3.Connection]:
    """Run the block atomically. Nested calls become savepoints."""
    if conn.isolation_level is not None:
        raise RuntimeError("transaction() requires a connection opened with isolation_level=None.")
    if mode not in _MODES:
        raise ValueError(f"unsupported transaction mode: {mode!r}")

    if conn.in_transaction:
        name = f"sp_{uuid.uuid4().hex}"
        conn.execute(f'SAVEPOINT "{name}"')
        try:
            yield conn
        except BaseException:
            if conn.in_transaction:
                conn.execute(f'ROLLBACK TO SAVEPOINT "{name}"')
                conn.execute(f'RELEASE SAVEPOINT "{name}"')
            raise
        else:
            conn.execute(f'RELEASE SAVEPOINT "{name}"')
        return

    conn.execute(f"BEGIN {mode}")
    try:
        yield conn
    except BaseException:
        _rollback_quietly(conn)
        raise
    try:
        conn.execute("COMMIT")
    except BaseException:
        _rollback_quietly(conn)
        raise


__all__ = ["TransactionMode", "transaction"]
