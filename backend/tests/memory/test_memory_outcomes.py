"""OutcomeRepository.record_outcome: OutcomeFeedback -> OutcomeReceipt."""

from __future__ import annotations

import pytest

from backend.app.contracts.enums import LessonLifecycleStatus, OutcomeType, ProviderMode
from backend.app.contracts.retrieval import OutcomeFeedback, OutcomeReceipt
from backend.app.memory.db import (
    MemoryConflictError,
    MemoryCorruptionError,
    MemoryDatabase,
    MemoryNotFoundError,
    MemoryValidationError,
)
from backend.app.memory.enums import AuditEventType
from backend.app.memory.lifecycle import OutcomeRepository
from backend.app.memory.lifecycle import outcomes as outcomes_module
from backend.app.ports.base import PortNotFoundError


@pytest.fixture
def outcome_repo(memory_db, clock) -> OutcomeRepository:
    return OutcomeRepository(memory_db, clock=clock)


@pytest.fixture
def stored_lesson(lesson_repo, lesson_record, verification_report):
    return lesson_repo.import_lesson_record(lesson_record, verification_report=verification_report).record


def _count(db: MemoryDatabase, table: str) -> int:
    with db.connection() as c:
        return int(c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # table names are test constants


def test_record_outcome_returns_live_receipt(outcome_repo, stored_lesson, outcome_feedback) -> None:
    receipt = outcome_repo.record_outcome(outcome_feedback)
    assert isinstance(receipt, OutcomeReceipt)
    assert receipt.feedback_id == outcome_feedback.feedback_id
    assert receipt.receipt_id == f"outcome_receipt_{outcome_feedback.feedback_id}"
    assert receipt.recorded is True
    assert receipt.memory_mode is ProviderMode.LIVE and receipt.is_simulated is False
    assert outcome_repo.get_outcome(outcome_feedback.feedback_id) == outcome_feedback
    assert outcome_repo.list_outcomes(stored_lesson.lesson_id) == [outcome_feedback]
    assert outcome_repo.list_outcomes(stored_lesson.lesson_id, version=1) == [outcome_feedback]


def test_outcome_does_not_change_lifecycle(outcome_repo, lesson_repo, stored_lesson, outcome_feedback) -> None:
    failure = outcome_feedback.model_copy(update={"feedback_id": "feedback_fail_001", "outcome": OutcomeType.FAILURE})
    outcome_repo.record_outcome(failure)
    assert lesson_repo.get_lesson(stored_lesson.lesson_id).lifecycle_status is LessonLifecycleStatus.VERIFIED


def test_outcome_is_audited(outcome_repo, audit_repo, stored_lesson, outcome_feedback) -> None:
    outcome_repo.record_outcome(outcome_feedback, correlation_id="corr_outcome")
    event = [e for e in audit_repo.events_for_lesson(stored_lesson.lesson_id)
             if e.event_type is AuditEventType.OUTCOME_RECORDED]
    assert len(event) == 1
    assert event[0].entity_id == outcome_feedback.feedback_id
    assert event[0].details["outcome"] == outcome_feedback.outcome.value
    assert event[0].correlation_id == "corr_outcome"


def test_replay_is_idempotent(outcome_repo, memory_db, stored_lesson, outcome_feedback) -> None:
    first = outcome_repo.record_outcome(outcome_feedback)
    second = outcome_repo.record_outcome(outcome_feedback)
    assert second == first
    assert _count(memory_db, "outcomes") == 1


def test_conflicting_replay_is_rejected(outcome_repo, stored_lesson, outcome_feedback) -> None:
    outcome_repo.record_outcome(outcome_feedback)
    with pytest.raises(MemoryConflictError):
        outcome_repo.record_outcome(outcome_feedback.model_copy(update={"outcome": OutcomeType.FAILURE}))


@pytest.mark.parametrize("update", [{"lesson_id": "lesson_unknown"}, {"lesson_version": 2}])
def test_unknown_lesson_or_version(outcome_repo, memory_db, stored_lesson, outcome_feedback, update) -> None:
    with pytest.raises(MemoryNotFoundError) as info:
        outcome_repo.record_outcome(outcome_feedback.model_copy(update=update))
    assert isinstance(info.value, PortNotFoundError)
    assert _count(memory_db, "outcomes") == 0


@pytest.mark.parametrize("update", [{"reason": "no"}, {"lesson_version": 0},
                                    {"metrics": {f"m{i}": 1.0 for i in range(13)}}])
def test_invalid_feedback(outcome_repo, stored_lesson, outcome_feedback, update) -> None:
    with pytest.raises(MemoryValidationError):
        outcome_repo.record_outcome(outcome_feedback.model_copy(update=update))


def test_invalid_reads(outcome_repo) -> None:
    with pytest.raises(MemoryNotFoundError):
        outcome_repo.get_outcome("feedback_missing")
    with pytest.raises(MemoryValidationError):
        outcome_repo.list_outcomes("lesson_x", version=0)


def test_failure_rolls_back(outcome_repo, memory_db, stored_lesson, outcome_feedback, monkeypatch) -> None:
    monkeypatch.setattr(outcomes_module, "append_audit_event", lambda *a, **k: (_ for _ in ()).throw(RuntimeError()))
    with pytest.raises(RuntimeError):
        outcome_repo.record_outcome(outcome_feedback)
    monkeypatch.undo()
    assert _count(memory_db, "outcomes") == 0
    assert outcome_repo.record_outcome(outcome_feedback).recorded is True


def test_tampered_outcome_is_detected(outcome_repo, memory_db, stored_lesson, outcome_feedback) -> None:
    outcome_repo.record_outcome(outcome_feedback)
    with memory_db.connection() as c:
        c.execute("UPDATE outcomes SET outcome = 'FAILURE'")
    with pytest.raises(MemoryCorruptionError):
        outcome_repo.get_outcome(outcome_feedback.feedback_id)


def test_feedback_fixture_is_contract_valid(outcome_feedback) -> None:
    assert OutcomeFeedback.model_validate_json(outcome_feedback.model_dump_json()) == outcome_feedback
