"""MemoryDatabaseSettings: configurable path and validated options."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.memory.db import DEFAULT_DB_PATH, MemoryConfigurationError, MemoryDatabaseSettings
from backend.app.memory.db.settings import REPOSITORY_ROOT
from backend.app.ports.base import PortUnavailableError


def test_defaults_point_inside_repository_data_dir() -> None:
    settings = MemoryDatabaseSettings.from_env({})
    assert settings.path == DEFAULT_DB_PATH
    assert settings.path.is_relative_to(REPOSITORY_ROOT / "data")
    assert settings.busy_timeout_ms == 5000
    assert settings.require_fts5 is True
    assert settings.synchronous == "NORMAL"


def test_env_overrides_are_applied(tmp_path: Path) -> None:
    target = tmp_path / "custom" / "mem.sqlite3"
    settings = MemoryDatabaseSettings.from_env(
        {
            "MEMORY_DB_PATH": str(target),
            "MEMORY_DB_BUSY_TIMEOUT_MS": "1234",
            "MEMORY_DB_REQUIRE_FTS5": "false",
            "MEMORY_DB_SYNCHRONOUS": "full",
        }
    )
    assert settings.path == target.resolve()
    assert settings.busy_timeout_ms == 1234
    assert settings.require_fts5 is False
    assert settings.synchronous == "FULL"


def test_relative_path_resolves_against_repository_root() -> None:
    settings = MemoryDatabaseSettings.from_env({"MEMORY_DB_PATH": "data/memory/alt.sqlite3"})
    assert settings.path == (REPOSITORY_ROOT / "data" / "memory" / "alt.sqlite3").resolve()


@pytest.mark.parametrize("bad", ["", "   ", ":memory:", "file:memdb?mode=memory&cache=shared", "a\x00b"])
def test_rejects_non_file_paths(bad: str) -> None:
    with pytest.raises(MemoryConfigurationError):
        MemoryDatabaseSettings.from_env({"MEMORY_DB_PATH": bad})


def test_rejects_directory_path(tmp_path: Path) -> None:
    with pytest.raises(MemoryConfigurationError):
        MemoryDatabaseSettings(path=tmp_path)


@pytest.mark.parametrize("bad", ["-1", "600001", "abc", "1.5"])
def test_rejects_invalid_busy_timeout(bad: str, tmp_path: Path) -> None:
    with pytest.raises(MemoryConfigurationError):
        MemoryDatabaseSettings.from_env({"MEMORY_DB_PATH": str(tmp_path / "x.db"), "MEMORY_DB_BUSY_TIMEOUT_MS": bad})


def test_rejects_invalid_bool_and_synchronous(tmp_path: Path) -> None:
    base = {"MEMORY_DB_PATH": str(tmp_path / "x.db")}
    with pytest.raises(MemoryConfigurationError):
        MemoryDatabaseSettings.from_env({**base, "MEMORY_DB_REQUIRE_FTS5": "maybe"})
    with pytest.raises(MemoryConfigurationError):
        MemoryDatabaseSettings.from_env({**base, "MEMORY_DB_SYNCHRONOUS": "OFF"})


def test_settings_are_immutable(tmp_path: Path) -> None:
    settings = MemoryDatabaseSettings(path=tmp_path / "x.db")
    with pytest.raises(AttributeError):
        settings.busy_timeout_ms = 1  # type: ignore[misc]


def test_configuration_error_is_a_port_error_for_orchestration() -> None:
    with pytest.raises(PortUnavailableError) as info:
        MemoryDatabaseSettings.from_env({"MEMORY_DB_PATH": ":memory:"})
    assert info.value.code.value == "MEMORY_DEPENDENCY_UNAVAILABLE"
    assert info.value.retryable is False
