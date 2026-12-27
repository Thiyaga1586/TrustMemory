"""Configuration for the collective-memory SQLite database.

Kept separate from Member 1's ``backend.app.core.config.Settings`` so the memory
subsystem can be configured and tested without touching orchestration settings.

Environment variables (all optional):

- ``MEMORY_DB_PATH``: database file. Relative paths resolve against the repository root.
  Default: ``data/memory/trustmemory_memory.sqlite3``.
- ``MEMORY_DB_BUSY_TIMEOUT_MS``: SQLite busy timeout, 0-600000. Default 5000.
- ``MEMORY_DB_REQUIRE_FTS5``: ``true``/``false``. Default ``true``.
- ``MEMORY_DB_SYNCHRONOUS``: ``NORMAL`` or ``FULL``. Default ``NORMAL`` (safe with WAL).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .errors import MemoryConfigurationError

#: Repository root: backend/app/memory/db/settings.py -> parents[4].
REPOSITORY_ROOT: Path = Path(__file__).resolve().parents[4]
DEFAULT_DB_PATH: Path = REPOSITORY_ROOT / "data" / "memory" / "trustmemory_memory.sqlite3"

DEFAULT_BUSY_TIMEOUT_MS = 5000
MAX_BUSY_TIMEOUT_MS = 600_000

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _parse_bool(name: str, raw: str) -> bool:
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise MemoryConfigurationError(f"{name} must be a boolean (true/false).")


def resolve_db_path(raw: str | os.PathLike[str], *, base: Path = REPOSITORY_ROOT) -> Path:
    """Validate and resolve a database path. In-memory and URI databases are refused:
    every connection must see the same durable file."""
    text = os.fspath(raw).strip()
    if not text:
        raise MemoryConfigurationError("MEMORY_DB_PATH must not be empty.")
    if text == ":memory:" or text.lower().startswith("file:"):
        raise MemoryConfigurationError(
            "MEMORY_DB_PATH must be a filesystem path; in-memory and URI databases are not supported."
        )
    if "\x00" in text:
        raise MemoryConfigurationError("MEMORY_DB_PATH contains an invalid character.")
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = base / path
    path = path.resolve()
    if path.exists() and path.is_dir():
        raise MemoryConfigurationError("MEMORY_DB_PATH points to a directory, not a database file.")
    return path


@dataclass(frozen=True)
class MemoryDatabaseSettings:
    """Immutable, validated settings for one memory database."""

    path: Path = DEFAULT_DB_PATH
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS
    require_fts5: bool = True
    synchronous: Literal["NORMAL", "FULL"] = "NORMAL"

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", resolve_db_path(self.path))
        if isinstance(self.busy_timeout_ms, bool) or not isinstance(self.busy_timeout_ms, int):
            raise MemoryConfigurationError("busy_timeout_ms must be an integer.")
        if not 0 <= self.busy_timeout_ms <= MAX_BUSY_TIMEOUT_MS:
            raise MemoryConfigurationError(f"busy_timeout_ms must be between 0 and {MAX_BUSY_TIMEOUT_MS}.")
        if self.synchronous not in ("NORMAL", "FULL"):
            raise MemoryConfigurationError("synchronous must be NORMAL or FULL.")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "MemoryDatabaseSettings":
        source = os.environ if environ is None else environ
        raw_path = source.get("MEMORY_DB_PATH")
        path = resolve_db_path(raw_path) if raw_path is not None else DEFAULT_DB_PATH

        raw_timeout = source.get("MEMORY_DB_BUSY_TIMEOUT_MS")
        if raw_timeout is None or not raw_timeout.strip():
            busy_timeout_ms = DEFAULT_BUSY_TIMEOUT_MS
        else:
            try:
                busy_timeout_ms = int(raw_timeout.strip())
            except ValueError:
                raise MemoryConfigurationError("MEMORY_DB_BUSY_TIMEOUT_MS must be an integer.") from None

        raw_fts = source.get("MEMORY_DB_REQUIRE_FTS5")
        require_fts5 = True if raw_fts is None or not raw_fts.strip() else _parse_bool("MEMORY_DB_REQUIRE_FTS5", raw_fts)

        synchronous = (source.get("MEMORY_DB_SYNCHRONOUS") or "NORMAL").strip().upper()
        if synchronous not in ("NORMAL", "FULL"):
            raise MemoryConfigurationError("MEMORY_DB_SYNCHRONOUS must be NORMAL or FULL.")

        return cls(
            path=path,
            busy_timeout_ms=busy_timeout_ms,
            require_fts5=require_fts5,
            synchronous=synchronous,  # type: ignore[arg-type]
        )


__all__ = [
    "DEFAULT_BUSY_TIMEOUT_MS",
    "DEFAULT_DB_PATH",
    "MAX_BUSY_TIMEOUT_MS",
    "MemoryDatabaseSettings",
    "REPOSITORY_ROOT",
    "resolve_db_path",
]
