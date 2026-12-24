"""Shared plumbing for Member 2 repositories.

Every public repository method either opens its own unit of work on the
``MemoryDatabase`` or joins a caller-supplied connection (``conn=...``) as a nested
savepoint, so a future ``MemoryPort`` adapter can compose several repository calls into
one atomic transaction. All SQL uses ``?`` parameters; identifiers are never interpolated.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Generic, TypeVar

from pydantic import BaseModel, TypeAdapter, ValidationError

from backend.app.contracts.base import Identifier, utc_now
from backend.app.memory.db import (
    MemoryCorruptionError,
    MemoryDatabase,
    MemoryValidationError,
    transaction,
    translate_sqlite_error,
)
from backend.app.ports.base import PortError

ModelT = TypeVar("ModelT", bound=BaseModel)
ItemT = TypeVar("ItemT")
Clock = Callable[[], datetime]

MAX_KEY_LENGTH = 128
DEFAULT_ACTOR = "member2_memory_service"
_IDENTIFIER: TypeAdapter[str] = TypeAdapter(Identifier)


class RepositoryBase:
    def __init__(self, db: MemoryDatabase, *, clock: Clock = utc_now) -> None:
        self._db = db
        self._clock = clock

    @contextmanager
    def _write(self, conn: sqlite3.Connection | None = None) -> Iterator[sqlite3.Connection]:
        """Atomic write scope: own ``BEGIN IMMEDIATE`` transaction or a savepoint in ``conn``."""
        if conn is None:
            with self._db.transaction(mode="IMMEDIATE") as own:
                yield own
            return
        try:
            with transaction(conn) as joined:
                yield joined
        except sqlite3.Error as exc:
            raise translate_sqlite_error(exc) from exc

    @contextmanager
    def _read(self, conn: sqlite3.Connection | None = None) -> Iterator[sqlite3.Connection]:
        """Consistent read snapshot (deferred transaction under WAL)."""
        if conn is None:
            with self._db.transaction(mode="DEFERRED") as own:
                yield own
            return
        try:
            yield conn
        except sqlite3.Error as exc:
            raise translate_sqlite_error(exc) from exc


def revalidate(model: ModelT, expected: type[ModelT], *, what: str) -> ModelT:
    """Re-run full contract validation.

    ``model_copy``/``model_construct`` bypass validators, so repository inputs are
    round-tripped through JSON to guarantee only contract-valid data is persisted.
    """
    if not isinstance(model, expected):
        raise MemoryValidationError(f"{what} must be a {expected.__name__}.")
    try:
        return expected.model_validate_json(model.model_dump_json())
    except ValidationError as exc:
        raise MemoryValidationError(f"{what} violates the shared contract: {_first_error(exc)}") from None


def load_model(raw: str, expected: type[ModelT], *, what: str) -> ModelT:
    """Parse stored JSON back into a contract model; corruption is a storage error."""
    try:
        return expected.model_validate_json(raw)
    except ValidationError:
        raise MemoryCorruptionError(f"Stored {what} no longer satisfies the shared contract.") from None


def _first_error(exc: ValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return "invalid value"
    first = errors[0]
    loc = ".".join(str(part) for part in first.get("loc", ())) or "value"
    return f"{loc[:80]}: {str(first.get('msg', 'invalid value'))[:160]}"


def require_key(value: object, *, name: str) -> str:
    """Validate an opaque key (idempotency key, actor). Exact value is preserved."""
    if not isinstance(value, str) or not value.strip():
        raise MemoryValidationError(f"{name} must be a non-empty string.")
    if len(value) > MAX_KEY_LENGTH:
        raise MemoryValidationError(f"{name} must be at most {MAX_KEY_LENGTH} characters.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise MemoryValidationError(f"{name} must not contain control characters.")
    return value


def require_identifier(value: object, *, name: str) -> str:
    """Validate against the contracts' ``Identifier`` pattern (used for lookups)."""
    try:
        return _IDENTIFIER.validate_python(value)
    except ValidationError:
        raise MemoryValidationError(f"{name} is not a valid identifier.") from None


# ------------------------------------------------------------------ pagination
@dataclass(frozen=True)
class Page(Generic[ItemT]):
    """One offset-based page. ``has_more`` is exact: one extra row is fetched to decide it."""

    items: list[ItemT] = field(default_factory=list)
    limit: int = 0
    offset: int = 0
    has_more: bool = False

    @property
    def next_offset(self) -> int | None:
        return self.offset + len(self.items) if self.has_more else None


def require_limit(value: object, *, maximum: int, name: str = "limit") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise MemoryValidationError(f"{name} must be an integer between 1 and {maximum}.")
    return value


def require_offset(value: object, *, name: str = "offset") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise MemoryValidationError(f"{name} must be an integer >= 0.")
    return value


def page_of(rows: list[ItemT], *, limit: int, offset: int) -> "Page[ItemT]":
    """Build a page from up to ``limit + 1`` fetched rows."""
    return Page(items=list(rows[:limit]), limit=limit, offset=offset, has_more=len(rows) > limit)


__all__ = [
    "Clock",
    "Page",
    "page_of",
    "require_limit",
    "require_offset",
    "DEFAULT_ACTOR",
    "PortError",
    "RepositoryBase",
    "load_model",
    "require_identifier",
    "require_key",
    "revalidate",
]
