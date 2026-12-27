"""Typed storage errors for the collective-memory SQLite layer.

Every error subclasses Member 1's ``PortError`` hierarchy so that, once the live
``MemoryPort`` adapter is wired in, orchestration handles storage failures through the
existing ``PortUnavailableError`` / ``PortConflictError`` paths. Messages are safe to
show to clients: they never include SQL text, bound parameters or file contents.
"""

from __future__ import annotations

import sqlite3

from backend.app.contracts.errors import ErrorCode
from backend.app.ports.base import (
    PortConflictError,
    PortError,
    PortNotFoundError,
    PortUnavailableError,
    PortValidationError,
)

_STAGE = "MEMORY_STORAGE"
_BUSY_ERROR_NAMES = frozenset({"SQLITE_BUSY", "SQLITE_LOCKED", "SQLITE_BUSY_SNAPSHOT", "SQLITE_BUSY_RECOVERY"})


class MemoryStorageError(PortUnavailableError):
    """The memory database could not complete an operation."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(
            message,
            code=ErrorCode.MEMORY_DEPENDENCY_UNAVAILABLE,
            retryable=retryable,
            stage=_STAGE,
        )


class MemoryConfigurationError(MemoryStorageError):
    """Invalid memory database configuration (path, timeouts, ...)."""


class MemorySchemaError(MemoryStorageError):
    """Schema is missing, unknown, newer than this code, or was tampered with."""


class MemoryDatabaseBusyError(MemoryStorageError):
    """The database stayed locked longer than the configured busy timeout."""

    def __init__(self, message: str = "Memory database is busy; retry the operation.") -> None:
        super().__init__(message, retryable=True)


class Fts5UnavailableError(MemoryStorageError):
    """The SQLite build in use does not provide the FTS5 extension."""


class MemoryIntegrityError(PortConflictError):
    """A write violated a storage invariant (FK, UNIQUE, CHECK or append-only rule)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code=ErrorCode.VALIDATION_ERROR, retryable=False, stage=_STAGE)


class MemoryConflictError(PortConflictError):
    """A request conflicts with stored state (idempotency-key reuse, stale version, ...)."""

    def __init__(self, message: str, *, code: ErrorCode = ErrorCode.VALIDATION_ERROR) -> None:
        super().__init__(message, code=code, retryable=False, stage=_STAGE)


class MemoryNotFoundError(PortNotFoundError):
    """Requested record does not exist (or is not visible to the requester).

    Uses ``INVALID_REQUEST`` like Member 1's fake adapter: the frozen contracts define
    no dedicated lesson/episode not-found code.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, code=ErrorCode.INVALID_REQUEST, retryable=False, stage=_STAGE)


class MemoryValidationError(PortValidationError):
    """Input violates the shared contracts or repository preconditions."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code=ErrorCode.VALIDATION_ERROR, retryable=False, stage=_STAGE)


class MemoryCorruptionError(MemoryStorageError):
    """A stored record no longer reconstructs into a valid, self-consistent contract model."""


def _is_busy(exc: sqlite3.Error) -> bool:
    name = getattr(exc, "sqlite_errorname", None)
    if isinstance(name, str) and name in _BUSY_ERROR_NAMES:
        return True
    text = str(exc).lower()
    return "database is locked" in text or "database table is locked" in text or "database is busy" in text


def _constraint_summary(exc: sqlite3.IntegrityError) -> str:
    """Short, non-sensitive description of the violated constraint."""
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else "constraint failed"
    return text[:200]


def translate_sqlite_error(exc: sqlite3.Error) -> PortError:
    """Map a raw ``sqlite3`` exception onto the shared port error hierarchy."""
    if isinstance(exc, sqlite3.IntegrityError):
        return MemoryIntegrityError(f"Memory storage invariant violated: {_constraint_summary(exc)}.")
    if isinstance(exc, sqlite3.OperationalError) and _is_busy(exc):
        return MemoryDatabaseBusyError()
    return MemoryStorageError(f"Memory database operation failed ({type(exc).__name__}).")


__all__ = [
    "Fts5UnavailableError",
    "MemoryConfigurationError",
    "MemoryConflictError",
    "MemoryCorruptionError",
    "MemoryDatabaseBusyError",
    "MemoryIntegrityError",
    "MemoryNotFoundError",
    "MemoryValidationError",
    "MemorySchemaError",
    "MemoryStorageError",
    "translate_sqlite_error",
]
