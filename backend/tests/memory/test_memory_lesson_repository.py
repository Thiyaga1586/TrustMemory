"""LessonRepository: candidates, idempotency, versions, import, reconstruction, rollback."""

from __future__ import annotations

import threading

import pytest

from backend.app.contracts.enums import FaultType, LessonLifecycleStatus
from backend.app.contracts.errors import ErrorCode
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.memory.db import (
    MemoryConflictError,
    MemoryCorruptionError,
    MemoryDatabase,
    MemoryNotFoundError,
    MemoryValidationError,
    transaction,
)
from backend.app.memory.enums import AuditEventType, MemoryTier
from backend.app.memory.repositories import EpisodeRepository, LessonRepository
from backend.app.memory.repositories import lessons as lessons_module
from backend.app.ports.base import PortConflictError, PortNotFoundError


def _count(db: MemoryDatabase, table: str) -> int:
    with db.connection() as c:
        return int(c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # table names are test constants


def _revised(draft: LessonDraft, n: int) -> LessonDraft:
    data = draft.model_dump(mode="json")
    data["title"] = f"Revision {n}: {draft.title}"[:160]
    data["expected_effects"] = [*draft.expected_effects[:9], f"revision {n} clarifies the expected effect"]
    return LessonDraft.model_validate(data)


def _candidate(record: LessonRecord) -> LessonRecord:
    return record.model_copy(
        update={"lifecycle_status": LessonLifecycleStatus.CANDIDATE, "verification_id": None,
                "verification_policy_version": None}
    )


# ===================================================================== publish
def test_publish_creates_candidate_version_one(lesson_repo, audit_repo, memory_db, lesson_draft) -> None:
    result = lesson_repo.publish_candidate(lesson_draft, "idem_publish_001", correlation_id="corr_pub")
    record = result.record
    assert result.created is True and result.memory_tier is MemoryTier.SHARED
    assert isinstance(record, LessonRecord)
    assert record.lesson_id == "lesson_test_0001"
    assert record.version == 1
    assert record.lifecycle_status is LessonLifecycleStatus.CANDIDATE
    assert record.draft == lesson_draft
    assert record.idempotency_key == "idem_publish_001"
    assert record.verification_id is None and record.verification_policy_version is None
    assert record.authority == "MEMBER_2_MEMORY_SERVICE"
    assert record.created_at == record.updated_at

    assert _count(memory_db, "lesson_claims") == len(lesson_draft.claims)
    assert _count(memory_db, "lesson_reference_evidence") == len(lesson_draft.reference_evidence)
    assert _count(memory_db, "provenance") == 1
    events = audit_repo.events_for_lesson(record.lesson_id)
    assert [e.event_type for e in events] == [AuditEventType.CANDIDATE_PUBLISHED]
    assert events[0].to_status is LessonLifecycleStatus.CANDIDATE
    assert events[0].correlation_id == "corr_pub"


def test_read_back_reconstructs_identical_contract(lesson_repo, lesson_draft) -> None:
    created = lesson_repo.publish_candidate(lesson_draft, "idem_rt").record
    loaded = lesson_repo.get_lesson(created.lesson_id)
    assert loaded == created
    assert loaded.model_dump_json() == created.model_dump_json()
    assert LessonRecord.model_validate_json(loaded.model_dump_json()) == loaded


def test_publish_replay_returns_same_record(lesson_repo, audit_repo, memory_db, lesson_draft) -> None:
    first = lesson_repo.publish_candidate(lesson_draft, "idem_replay")
    second = lesson_repo.publish_candidate(lesson_draft, "idem_replay")
    assert second.created is False
    assert second.record == first.record
    assert _count(memory_db, "lessons") == 1
    assert _count(memory_db, "lesson_versions") == 1
    assert [e.event_type for e in audit_repo.events_for_lesson(first.record.lesson_id)] == [
        AuditEventType.CANDIDATE_PUBLISHED,
        AuditEventType.CANDIDATE_PUBLISH_REPLAYED,
    ]


def test_key_reuse_with_different_draft_is_conflict(lesson_repo, memory_db, lesson_draft) -> None:
    lesson_repo.publish_candidate(lesson_draft, "idem_reuse")
    with pytest.raises(MemoryConflictError) as info:
        lesson_repo.publish_candidate(_revised(lesson_draft, 1), "idem_reuse")
    assert isinstance(info.value, PortConflictError)
    assert info.value.code is ErrorCode.CANDIDATE_PUBLICATION_FAILED
    assert _count(memory_db, "lesson_versions") == 1


def test_key_reuse_with_different_tier_is_conflict(lesson_repo, lesson_draft) -> None:
    lesson_repo.publish_candidate(lesson_draft, "idem_tier")
    with pytest.raises(MemoryConflictError):
        lesson_repo.publish_candidate(lesson_draft, "idem_tier", memory_tier=MemoryTier.REFERENCE)


def test_distinct_keys_create_distinct_lessons(lesson_repo, memory_db, lesson_draft) -> None:
    a = lesson_repo.publish_candidate(lesson_draft, "idem_a").record
    b = lesson_repo.publish_candidate(lesson_draft, "idem_b").record
    assert a.lesson_id != b.lesson_id
    assert _count(memory_db, "lessons") == 2
    assert _count(memory_db, "provenance") == 1  # identical provenance stored once


def test_reference_tier_and_private_tier_rejected(lesson_repo, lesson_draft) -> None:
    ref = lesson_repo.publish_candidate(lesson_draft, "idem_ref", memory_tier=MemoryTier.REFERENCE)
    assert ref.memory_tier is MemoryTier.REFERENCE
    assert lesson_repo.get_memory_tier(ref.record.lesson_id) is MemoryTier.REFERENCE
    for bad in (MemoryTier.PRIVATE, "SECRET"):
        with pytest.raises(MemoryValidationError):
            lesson_repo.publish_candidate(lesson_draft, "idem_bad_tier", memory_tier=bad)


def test_sql_metacharacters_in_key_are_stored_verbatim(lesson_repo, memory_db, lesson_draft) -> None:
    key = "x'); DROP TABLE lessons; --"
    created = lesson_repo.publish_candidate(lesson_draft, key).record
    assert created.idempotency_key == key
    assert lesson_repo.find_by_idempotency_key(key) == created
    assert _count(memory_db, "lessons") == 1


def test_concurrent_publishers_with_same_key_create_one_lesson(memory_db, lesson_draft) -> None:
    results, errors = [], []
    barrier = threading.Barrier(6)

    def worker() -> None:
        repo = LessonRepository(memory_db)
        barrier.wait()
        try:
            results.append(repo.publish_candidate(lesson_draft, "idem_concurrent"))
        except Exception as exc:  # pragma: no cover - surfaced by assertion below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert sum(r.created for r in results) == 1
    assert len({r.record.lesson_id for r in results}) == 1
    assert _count(memory_db, "lessons") == 1


# ============================================================ invalid input
@pytest.mark.parametrize("key", ["", "   ", "k" * 129, "bad\nkey", None, 42])
def test_invalid_idempotency_keys(lesson_repo, lesson_draft, key) -> None:
    with pytest.raises(MemoryValidationError):
        lesson_repo.publish_candidate(lesson_draft, key)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "update",
    [
        {"fault_type": FaultType.LOCK_CONTENTION},  # must match scope.fault_type
        {"claims": []},
        {"title": "x"},
        {"expected_effects": []},
    ],
)
def test_contract_invalid_drafts_are_rejected(lesson_repo, memory_db, lesson_draft, update) -> None:
    with pytest.raises(MemoryValidationError):
        lesson_repo.publish_candidate(lesson_draft.model_copy(update=update), "idem_invalid")
    assert _count(memory_db, "lessons") == 0


def test_non_draft_input_rejected(lesson_repo, lesson_draft) -> None:
    with pytest.raises(MemoryValidationError):
        lesson_repo.publish_candidate(lesson_draft.model_dump(), "idem_dict")  # type: ignore[arg-type]


def test_generated_id_must_be_valid_and_unused(memory_db, lesson_draft) -> None:
    bad = LessonRepository(memory_db, id_factory=lambda: "not a valid id")
    with pytest.raises(MemoryValidationError):
        bad.publish_candidate(lesson_draft, "idem_badid")
    fixed = LessonRepository(memory_db, id_factory=lambda: "lesson_fixed")
    fixed.publish_candidate(lesson_draft, "idem_fixed_1")
    with pytest.raises(MemoryConflictError):
        fixed.publish_candidate(lesson_draft, "idem_fixed_2")


# =================================================================== reads
def test_get_lesson_errors(lesson_repo, lesson_draft) -> None:
    created = lesson_repo.publish_candidate(lesson_draft, "idem_get").record
    with pytest.raises(MemoryNotFoundError) as info:
        lesson_repo.get_lesson("lesson_missing")
    assert isinstance(info.value, PortNotFoundError)
    with pytest.raises(MemoryNotFoundError):
        lesson_repo.get_lesson(created.lesson_id, version=2)
    for bad_version in (0, -1, True, "1"):
        with pytest.raises(MemoryValidationError):
            lesson_repo.get_lesson(created.lesson_id, version=bad_version)  # type: ignore[arg-type]
    with pytest.raises(MemoryValidationError):
        lesson_repo.get_lesson("bad id")
    with pytest.raises(MemoryNotFoundError):
        lesson_repo.get_lesson_history("lesson_missing")
    assert lesson_repo.find_by_idempotency_key("idem_unknown") is None


# ================================================================ versions
def test_version_history(lesson_repo, audit_repo, memory_db, lesson_draft) -> None:
    v1 = lesson_repo.publish_candidate(lesson_draft, "idem_v1").record
    v2 = lesson_repo.create_version(v1.lesson_id, _revised(lesson_draft, 2), idempotency_key="idem_v2",
                                    expected_current_version=1, reason="clarified effects").record
    v3 = lesson_repo.create_version(v1.lesson_id, _revised(lesson_draft, 3), idempotency_key="idem_v3",
                                    expected_current_version=2).record

    assert [v2.version, v3.version] == [2, 3]
    assert v2.lifecycle_status is LessonLifecycleStatus.CANDIDATE
    assert lesson_repo.get_lesson(v1.lesson_id) == v3
    assert lesson_repo.get_lesson(v1.lesson_id, version=1) == v1
    assert lesson_repo.get_lesson(v1.lesson_id, version=2) == v2
    assert lesson_repo.get_lesson_history(v1.lesson_id) == [v1, v2, v3]
    assert v1.created_at < v2.created_at < v3.created_at

    with memory_db.connection() as c:
        supersedes = [r[0] for r in c.execute("SELECT supersedes_version FROM lesson_versions ORDER BY version")]
        lesson_row = c.execute("SELECT current_version, created_at, updated_at FROM lessons").fetchone()
    assert supersedes == [None, 1, 2]
    assert lesson_row["current_version"] == 3
    assert lesson_row["updated_at"] > lesson_row["created_at"]
    events = audit_repo.events_for_lesson(v1.lesson_id)
    assert [e.event_type for e in events] == [
        AuditEventType.CANDIDATE_PUBLISHED,
        AuditEventType.LESSON_VERSION_CREATED,
        AuditEventType.LESSON_VERSION_CREATED,
    ]
    assert events[1].details["supersedes_version"] == 1 and events[1].reason == "clarified effects"


def test_stale_expected_version_is_conflict(lesson_repo, lesson_draft) -> None:
    v1 = lesson_repo.publish_candidate(lesson_draft, "idem_stale_v1").record
    lesson_repo.create_version(v1.lesson_id, _revised(lesson_draft, 2), idempotency_key="idem_stale_v2",
                               expected_current_version=1)
    with pytest.raises(MemoryConflictError, match="version conflict"):
        lesson_repo.create_version(v1.lesson_id, _revised(lesson_draft, 3), idempotency_key="idem_stale_v3",
                                   expected_current_version=1)
    assert lesson_repo.get_lesson(v1.lesson_id).version == 2


def test_create_version_replay_and_rules(lesson_repo, lesson_draft) -> None:
    v1 = lesson_repo.publish_candidate(lesson_draft, "idem_rules_v1").record
    revised = _revised(lesson_draft, 2)
    v2 = lesson_repo.create_version(v1.lesson_id, revised, idempotency_key="idem_rules_v2", expected_current_version=1)
    replay = lesson_repo.create_version(v1.lesson_id, revised, idempotency_key="idem_rules_v2",
                                        expected_current_version=1)
    assert replay.created is False and replay.record == v2.record

    with pytest.raises(MemoryConflictError, match="identical"):
        lesson_repo.create_version(v1.lesson_id, revised, idempotency_key="idem_rules_dup",
                                   expected_current_version=2)
    other_fault = lesson_draft.model_dump(mode="json")
    other_fault["fault_type"] = other_fault["scope"]["fault_type"] = "LOCK_CONTENTION"
    with pytest.raises(MemoryValidationError, match="fault_type"):
        lesson_repo.create_version(v1.lesson_id, LessonDraft.model_validate(other_fault),
                                   idempotency_key="idem_rules_fault", expected_current_version=2)
    with pytest.raises(MemoryNotFoundError):
        lesson_repo.create_version("lesson_missing", revised, idempotency_key="idem_rules_x", expected_current_version=1)
    other = lesson_repo.publish_candidate(lesson_draft, "idem_rules_other").record
    with pytest.raises(MemoryConflictError):  # key belongs to another lesson
        lesson_repo.create_version(other.lesson_id, revised, idempotency_key="idem_rules_v2",
                                   expected_current_version=1)
    with pytest.raises(MemoryValidationError):
        lesson_repo.create_version(v1.lesson_id, _revised(lesson_draft, 9), idempotency_key="idem_rules_y",
                                   expected_current_version=0)


# ================================================================== import
def test_import_verified_record_with_bound_report(lesson_repo, memory_db, lesson_record, verification_report) -> None:
    result = lesson_repo.import_lesson_record(lesson_record, verification_report=verification_report)
    assert result.created is True
    assert result.record == lesson_record
    assert lesson_repo.get_lesson(lesson_record.lesson_id, version=1) == lesson_record
    with memory_db.connection() as c:
        ref = c.execute("SELECT * FROM verification_references").fetchone()
    assert ref["verification_id"] == lesson_record.verification_id
    assert ref["applied_status"] == "VERIFIED" and ref["verifier_mode"] == "FAKE" and ref["is_simulated"] == 1

    again = lesson_repo.import_lesson_record(lesson_record, verification_report=verification_report)
    assert again.created is False
    with pytest.raises(MemoryConflictError):
        lesson_repo.import_lesson_record(lesson_record.model_copy(update={"lifecycle_status":
                                         LessonLifecycleStatus.CONDITIONAL}), verification_report=verification_report)


def test_import_requires_bound_verification(lesson_repo, memory_db, lesson_record, verification_report) -> None:
    with pytest.raises(MemoryValidationError, match="VerificationReport"):
        lesson_repo.import_lesson_record(lesson_record)
    stale = verification_report.model_copy(update={"policy_version": "verification-policy-2025.9"})
    with pytest.raises(MemoryValidationError, match="not bound"):
        lesson_repo.import_lesson_record(lesson_record, verification_report=stale)
    partial = verification_report.model_copy(update={"claim_assessments": verification_report.claim_assessments[:1]})
    with pytest.raises(MemoryValidationError, match="every lesson claim"):
        lesson_repo.import_lesson_record(lesson_record, verification_report=partial)
    no_ref = lesson_record.model_copy(update={"verification_id": None, "verification_policy_version": None})
    with pytest.raises(MemoryValidationError, match="must carry a verification_id"):
        lesson_repo.import_lesson_record(no_ref)
    with pytest.raises(MemoryValidationError):
        lesson_repo.import_lesson_record(_candidate(lesson_record), verification_report=verification_report)
    assert _count(memory_db, "lessons") == 0


def test_import_version_sequence(lesson_repo, lesson_record, lesson_draft) -> None:
    candidate = _candidate(lesson_record)
    with pytest.raises(MemoryValidationError, match="version 1"):
        lesson_repo.import_lesson_record(candidate.model_copy(update={"version": 2}))
    lesson_repo.import_lesson_record(candidate)
    v2 = candidate.model_copy(update={"version": 2, "draft": _revised(lesson_draft, 2), "idempotency_key": "idem_imp_2"})
    assert lesson_repo.import_lesson_record(v2).record.version == 2
    with pytest.raises(MemoryConflictError, match="one greater"):
        lesson_repo.import_lesson_record(
            candidate.model_copy(update={"version": 4, "idempotency_key": "idem_imp_4"})
        )
    with pytest.raises(MemoryConflictError, match="tier"):
        lesson_repo.import_lesson_record(
            candidate.model_copy(update={"version": 3, "idempotency_key": "idem_imp_3"}),
            memory_tier=MemoryTier.REFERENCE,
        )
    assert [r.version for r in lesson_repo.get_lesson_history(candidate.lesson_id)] == [1, 2]


# ============================================================== corruption
@pytest.mark.parametrize(
    "tamper",
    [
        "UPDATE lesson_claims SET statement = 'A tampered statement that differs from the draft.' WHERE ordinal = 0",
        "DELETE FROM lesson_claims WHERE ordinal = 0",
        "UPDATE lesson_versions SET title = 'Tampered lesson title'",
        "UPDATE lesson_versions SET draft_json = json_set(draft_json, '$.description', 'Tampered description text')",
        "UPDATE provenance SET source_run_id = 'run_tampered'",
    ],
)
def test_tampering_is_detected_on_read(lesson_repo, memory_db, lesson_draft, tamper: str) -> None:
    created = lesson_repo.publish_candidate(lesson_draft, "idem_tamper").record
    with memory_db.connection() as c:
        c.execute(tamper)
    with pytest.raises(MemoryCorruptionError):
        lesson_repo.get_lesson(created.lesson_id)


# ================================================================ rollback
def test_failure_mid_publish_rolls_back_everything(lesson_repo, memory_db, lesson_draft, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(lessons_module, "append_audit_event", boom)
    with pytest.raises(RuntimeError):
        lesson_repo.publish_candidate(lesson_draft, "idem_rollback")
    for table in ("lessons", "lesson_versions", "lesson_claims", "lesson_reference_evidence", "provenance",
                  "audit_events"):
        assert _count(memory_db, table) == 0, table
    monkeypatch.undo()
    assert lesson_repo.publish_candidate(lesson_draft, "idem_rollback").created is True


def test_failure_mid_version_keeps_previous_current(lesson_repo, memory_db, lesson_draft, monkeypatch) -> None:
    v1 = lesson_repo.publish_candidate(lesson_draft, "idem_rb_v1").record
    monkeypatch.setattr(lessons_module, "append_audit_event", lambda *a, **k: (_ for _ in ()).throw(RuntimeError()))
    with pytest.raises(RuntimeError):
        lesson_repo.create_version(v1.lesson_id, _revised(lesson_draft, 2), idempotency_key="idem_rb_v2",
                                   expected_current_version=1)
    monkeypatch.undo()
    assert lesson_repo.get_lesson(v1.lesson_id) == v1
    assert _count(memory_db, "lesson_versions") == 1


def test_episode_and_candidate_share_one_atomic_unit(memory_db, lesson_repo, episode_repo, experience,
                                                     lesson_draft) -> None:
    conn = memory_db.connect()
    try:
        with pytest.raises(RuntimeError):
            with transaction(conn):
                episode_repo.save_episode(experience, conn=conn)
                lesson_repo.publish_candidate(lesson_draft, "idem_atomic", conn=conn)
                raise RuntimeError("caller aborted")
        with transaction(conn):
            episode_repo.save_episode(experience, conn=conn)
            published = lesson_repo.publish_candidate(lesson_draft, "idem_atomic", conn=conn)
    finally:
        conn.close()
    assert _count(memory_db, "episodes") == 1
    assert lesson_repo.get_lesson(published.record.lesson_id) == published.record
