"""Shared fixtures for Member 2 memory database tests.

Every test gets its own temporary database file under pytest's ``tmp_path``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.contracts.experiences import ExperienceRecord
from backend.app.contracts.lessons import LessonRecord
from backend.app.contracts.retrieval import OutcomeFeedback
from backend.app.contracts.verification import VerificationReport
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
from backend.tests.memory.memory_seed import Seeder, load_fixture


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "memory" / "test_memory.sqlite3"


@pytest.fixture
def db_settings(db_path: Path) -> MemoryDatabaseSettings:
    return MemoryDatabaseSettings(path=db_path, busy_timeout_ms=2000)


@pytest.fixture
def raw_db(db_settings: MemoryDatabaseSettings) -> MemoryDatabase:
    """Configured but not yet migrated database."""
    return MemoryDatabase(db_settings)


@pytest.fixture
def memory_db(raw_db: MemoryDatabase) -> MemoryDatabase:
    """Fully initialised (migrated) database."""
    raw_db.initialize()
    return raw_db


@pytest.fixture
def conn(memory_db: MemoryDatabase):
    connection = memory_db.connect()
    try:
        yield connection
    finally:
        connection.close()


# ---------------------------------------------------------------- contract objects
@pytest.fixture
def experience() -> ExperienceRecord:
    return ExperienceRecord.model_validate(load_fixture("experience_record"))


@pytest.fixture
def lesson_record() -> LessonRecord:
    return LessonRecord.model_validate(load_fixture("lesson_record"))


@pytest.fixture
def verification_report() -> VerificationReport:
    return VerificationReport.model_validate(load_fixture("verification_report"))


@pytest.fixture
def outcome_feedback() -> OutcomeFeedback:
    return OutcomeFeedback.model_validate(load_fixture("outcome_feedback"))


@pytest.fixture
def seed() -> Seeder:
    return Seeder()


# ------------------------------------------------------------- repositories
@pytest.fixture
def lesson_draft():
    from backend.app.contracts.lessons import LessonDraft

    return LessonDraft.model_validate(load_fixture("lesson_draft"))


class StepClock:
    """Deterministic, strictly increasing UTC clock (1 second per call)."""

    def __init__(self) -> None:
        from datetime import datetime, timezone

        self._current = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self):
        from datetime import timedelta

        self._current = self._current + timedelta(seconds=1)
        return self._current


class SequentialIds:
    def __init__(self) -> None:
        self.issued = 0

    def __call__(self) -> str:
        self.issued += 1
        return f"lesson_test_{self.issued:04d}"


@pytest.fixture
def clock() -> StepClock:
    return StepClock()


@pytest.fixture
def lesson_repo(memory_db: MemoryDatabase, clock: StepClock):
    from backend.app.memory.repositories import LessonRepository

    return LessonRepository(memory_db, clock=clock, id_factory=SequentialIds())


@pytest.fixture
def episode_repo(memory_db: MemoryDatabase, clock: StepClock):
    from backend.app.memory.repositories import EpisodeRepository

    return EpisodeRepository(memory_db, clock=clock)


@pytest.fixture
def audit_repo(memory_db: MemoryDatabase):
    from backend.app.memory.repositories import AuditRepository

    return AuditRepository(memory_db)
