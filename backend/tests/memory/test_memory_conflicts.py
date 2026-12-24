"""Conflict detection, duplicate prevention, version changes, review workflow and audit."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from backend.app.contracts.enums import ClaimVerdict, LessonLifecycleStatus, OutcomeType
from backend.app.contracts.errors import ErrorCode
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.retrieval import OutcomeFeedback
from backend.app.memory.conflicts import (
    ConflictDetectionService,
    ConflictRepository,
    canonical_pair,
    conflict_id_for,
    polarity,
    scopes_overlap,
)
from backend.app.memory.db import (
    MemoryConflictError,
    MemoryDatabase,
    MemoryNotFoundError,
    MemoryValidationError,
    transaction,
)
from backend.app.memory.enums import (
    AuditEntityType,
    AuditEventType,
    ConflictResolution,
    ConflictSeverity,
    ConflictStatus,
    ConflictType,
)
from backend.app.memory.lifecycle import LifecycleService, OutcomeRepository
from backend.app.memory.repositories import AuditRepository, LessonRepository
from backend.tests.memory.memory_seed import load_fixture, make_report

S = LessonLifecycleStatus
T = ConflictType
CS = ConflictStatus
R = ConflictResolution


# ----------------------------------------------------------------- helpers
def variant(draft: LessonDraft, **changes: Any) -> LessonDraft:
    data = copy.deepcopy(draft.model_dump(mode="json"))
    for path, value in changes.items():
        target = data
        *parents, leaf = path.split(".")
        for key in parents:
            target = target[int(key)] if isinstance(target, list) else target[key]
        if isinstance(target, list):
            target[int(leaf)] = value
        else:
            target[leaf] = value
    return LessonDraft.model_validate(data)


def slower(draft: LessonDraft) -> LessonDraft:
    """Same lesson, but claim_001 says the index *increases* lookup latency."""
    return variant(
        draft,
        title="Index orders.customer_id slows read-heavy lookups",
        **{
            "claims.0.statement": "Creating a B-tree index on orders(customer_id) increases the p95 lookup latency "
            "of query_template_orders_lookup on a LARGE read-heavy PostgreSQL table.",
            "claims.0.expected_observation": "p95 lookup latency increases compared with the unindexed baseline",
        },
    )


@pytest.fixture
def lifecycle(memory_db: MemoryDatabase, clock, lesson_repo: LessonRepository) -> LifecycleService:
    return LifecycleService(memory_db, clock=clock, lessons=lesson_repo)


@pytest.fixture
def conflicts(memory_db: MemoryDatabase, clock) -> ConflictRepository:
    return ConflictRepository(memory_db, clock=clock)


@pytest.fixture
def detector(memory_db: MemoryDatabase, clock, lesson_repo: LessonRepository, conflicts: ConflictRepository):
    return ConflictDetectionService(memory_db, clock=clock, lessons=lesson_repo, conflicts=conflicts)


class Lessons:
    def __init__(self, repo: LessonRepository, lifecycle: LifecycleService) -> None:
        self.repo, self.lifecycle, self.n = repo, lifecycle, 0

    def add(self, draft: LessonDraft, status: S = S.CANDIDATE, **report: Any) -> LessonRecord:
        self.n += 1
        record = self.repo.publish_candidate(draft, f"idem_{self.n:04d}").record
        if status is S.CANDIDATE and not report:
            return record
        return self.verify(record, **report)

    def verify(self, record: LessonRecord, **report: Any) -> LessonRecord:
        self.n += 1
        return self.lifecycle.apply_verification_report(
            make_report(record, verification_id=f"ver_{self.n:04d}", live=True, **report)
        )


@pytest.fixture
def lessons(lesson_repo: LessonRepository, lifecycle: LifecycleService) -> Lessons:
    return Lessons(lesson_repo, lifecycle)


def types(records) -> list[ConflictType]:
    return sorted((r.conflict_type for r in records), key=lambda t: t.value)


def audit_types(memory_db: MemoryDatabase) -> list[str]:
    with memory_db.connection() as c:
        return [r[0] for r in c.execute("SELECT event_type FROM audit_events ORDER BY event_seq")]


# ----------------------------------------------------------------- pure helpers
def test_polarity_axes_negation_and_ambiguity() -> None:
    assert polarity("The index reduces lookup latency") == {"direction": -1}
    assert polarity("The index increases lookup latency") == {"direction": 1}
    assert polarity("The index does not reduce lookup latency") == {"direction": 1}
    assert polarity("Result set remains equivalent") == {"stability": 1}
    assert polarity("Result set changes") == {"stability": -1}
    assert polarity("Reduces read latency but increases write latency") == {}  # ambiguous, not guessed
    assert polarity("Overhead stays inside the budget") == {}


@pytest.mark.parametrize(
    ("changes", "overlap"),
    [
        ({}, True),
        ({"scope.workload_profile": "WRITE_HEAVY"}, False),
        ({"scope.table_size_band": "SMALL"}, False),
        ({"scope.minimum_database_version": "17.5", "scope.maximum_database_version": "18.0"}, False),
        ({"scope.minimum_database_version": "16.0", "scope.maximum_database_version": "18.0"}, True),
    ],
)
def test_scope_overlap(lesson_draft: LessonDraft, lesson_record: LessonRecord, changes: dict, overlap: bool) -> None:
    other = lesson_record.model_copy(update={"draft": variant(lesson_draft, **changes)})
    assert scopes_overlap(lesson_record.model_copy(update={"draft": lesson_draft}), other) is overlap


def test_conflict_ids_are_canonical() -> None:
    a, b = ("lesson_a", 1), ("lesson_b", 2)
    assert canonical_pair(b, a) == (a, b)
    assert conflict_id_for(T.CONTRADICTORY_CLAIMS, a, b) == conflict_id_for(T.CONTRADICTORY_CLAIMS, b, a)
    assert conflict_id_for(T.CONTRADICTORY_CLAIMS, a, b) != conflict_id_for(T.DUPLICATE_LESSON, a, b)
    assert conflict_id_for(T.CONTRADICTORY_CLAIMS, a, b) != conflict_id_for(T.CONTRADICTORY_CLAIMS, ("lesson_a", 2), b)


# ----------------------------------------------------------------- contradiction detection
def test_contradictory_claims_are_detected_with_evidence(
    lessons: Lessons, detector: ConflictDetectionService, lesson_draft: LessonDraft
) -> None:
    a = lessons.add(lesson_draft)
    b = lessons.add(slower(lesson_draft))
    report = detector.detect_for_lesson(b.lesson_id)
    assert types(report.created) == [T.CONTRADICTORY_CLAIMS]  # not also reported as a duplicate
    conflict = report.created[0]
    assert conflict.status is CS.OPEN
    assert conflict.severity is ConflictSeverity.HIGH  # CRITICAL claims, lessons not yet verified
    assert conflict.affected_versions == ((a.lesson_id, 1), (b.lesson_id, 1))
    assert conflict.is_current
    pair = conflict.evidence["claim_pairs"][0]
    assert (pair["claim_id"], pair["other_claim_id"], pair["opposing_axes"]) == ("claim_001", "claim_001", ["direction"])
    assert pair["subject_similarity"] >= 0.5
    assert {item["lesson_id"] for item in conflict.evidence["lessons"]} == {a.lesson_id, b.lesson_id}
    assert conflict.evidence["scope"]["workload_profile"] == "READ_HEAVY"


def test_contradiction_between_verified_lessons_is_critical(
    lessons: Lessons, detector: ConflictDetectionService, lesson_draft: LessonDraft
) -> None:
    lessons.add(lesson_draft, S.VERIFIED)
    b = lessons.add(slower(lesson_draft), S.VERIFIED)
    conflict = detector.detect_for_lesson(b.lesson_id).created[0]
    assert conflict.severity is ConflictSeverity.CRITICAL


def test_negated_claim_is_a_contradiction(
    lessons: Lessons, detector: ConflictDetectionService, lesson_draft: LessonDraft
) -> None:
    lessons.add(lesson_draft)
    b = lessons.add(
        variant(
            lesson_draft,
            title="Index orders.customer_id does not help",
            **{
                "claims.1.statement": "The result set returned by query_template_orders_lookup does not remain "
                "equivalent after the orders(customer_id) index is created.",
            },
        )
    )
    report = detector.detect_for_lesson(b.lesson_id)
    assert types(report.created) == [T.CONTRADICTORY_CLAIMS]
    assert report.created[0].evidence["claim_pairs"][0]["opposing_axes"] == ["stability"]


def test_opposite_claims_about_different_subjects_are_not_conflicts(
    lessons: Lessons, detector: ConflictDetectionService, lesson_draft: LessonDraft
) -> None:
    lessons.add(lesson_draft)
    b = lessons.add(
        variant(
            lesson_draft,
            title="Autovacuum tuning for nightly batch",
            description="Tune autovacuum so the nightly batch job keeps up with dead tuples on large tables.",
            **{
                "action.column_ids": ["status"],
                "claims.0.statement": "Aggressive autovacuum settings increase nightly batch job throughput "
                "on the archive partition.",
                "claims.0.expected_observation": "batch throughput increases on the archive partition",
            },
        )
    )
    assert detector.detect_for_lesson(b.lesson_id).created == []


def test_lessons_with_non_overlapping_scope_never_conflict(
    lessons: Lessons, detector: ConflictDetectionService, lesson_draft: LessonDraft
) -> None:
    lessons.add(lesson_draft)
    lessons.add(variant(slower(lesson_draft), **{"scope.workload_profile": "WRITE_HEAVY"}))
    assert detector.scan_all().created == []


def test_contradictory_action_effects_are_detected(
    lessons: Lessons, detector: ConflictDetectionService, lesson_draft: LessonDraft
) -> None:
    a = lessons.add(lesson_draft, S.VERIFIED)
    b = lessons.add(
        variant(
            lesson_draft,
            title="Index orders.customer_id regresses lookups",
            **{"expected_effects.0": "p95 lookup latency for query_template_orders_lookup increases versus baseline"},
        ),
        S.VERIFIED,
    )
    report = detector.detect_for_lesson(a.lesson_id)
    assert types(report.created) == [T.CONTRADICTORY_ACTIONS]
    conflict = report.created[0]
    assert conflict.severity is ConflictSeverity.HIGH
    assert conflict.evidence["action"] == {
        "action_id": "create_index",
        "database_engine": "POSTGRESQL",
        "table_id": "orders",
        "column_ids": ["customer_id"],
        "query_template_id": None,
    }
    assert conflict.evidence["effect_pairs"][0]["opposing_axes"] == ["direction"]
    assert b.lesson_id in {conflict.lesson_id, conflict.other_lesson_id}


def test_duplicate_lessons_are_detected(
    lessons: Lessons, detector: ConflictDetectionService, lesson_draft: LessonDraft
) -> None:
    lessons.add(lesson_draft)
    lessons.add(variant(lesson_draft, title=lesson_draft.title + " (copy)"))
    report = detector.scan_all()
    assert types(report.created) == [T.DUPLICATE_LESSON]
    assert report.created[0].severity is ConflictSeverity.LOW
    assert report.created[0].evidence["content_similarity"] >= 0.8


def test_verification_disagreement_is_detected(
    lessons: Lessons, detector: ConflictDetectionService, lesson_draft: LessonDraft
) -> None:
    good = lessons.add(lesson_draft, S.VERIFIED)
    bad = lessons.add(
        variant(lesson_draft, title="Index orders.customer_id for lookups (second agent)"),
        verdicts={"claim_001": ClaimVerdict.CONTRADICTED},
    )
    assert bad.lifecycle_status is S.NEEDS_REVIEW
    report = detector.detect_for_lesson(good.lesson_id)
    assert T.VERIFICATION_DISAGREEMENT in types(report.created)
    conflict = next(r for r in report.created if r.conflict_type is T.VERIFICATION_DISAGREEMENT)
    assert conflict.severity is ConflictSeverity.HIGH
    assert conflict.evidence["verified_lesson"]["lesson_id"] == good.lesson_id
    assert conflict.evidence["contradicted_lesson"]["contradicted_claim_ids"] == ["claim_001"]
    assert conflict.evidence["contradicted_lesson"]["verification_id"] == bad.verification_id


def _feedback(record: LessonRecord, outcome: OutcomeType, n: int) -> OutcomeFeedback:
    return OutcomeFeedback.model_validate(
        {
            **load_fixture("outcome_feedback"),
            "feedback_id": f"feedback_{n:04d}",
            "run_id": f"run_{n:04d}",
            "lesson_id": record.lesson_id,
            "lesson_version": record.version,
            "outcome": outcome.value,
        }
    )


def test_outcome_contradiction_for_verified_lesson(
    memory_db: MemoryDatabase, lessons: Lessons, detector: ConflictDetectionService, lesson_draft: LessonDraft
) -> None:
    record = lessons.add(lesson_draft, S.VERIFIED)
    outcomes = OutcomeRepository(memory_db)
    outcomes.record_outcome(_feedback(record, OutcomeType.SUCCESS, 1))
    outcomes.record_outcome(_feedback(record, OutcomeType.FAILURE, 2))
    assert detector.detect_for_lesson(record.lesson_id).created == []  # 1 failure is not enough
    outcomes.record_outcome(_feedback(record, OutcomeType.FAILURE, 3))
    outcomes.record_outcome(_feedback(record, OutcomeType.FAILURE, 4))
    conflict = detector.detect_for_lesson(record.lesson_id).created[0]
    assert conflict.conflict_type is T.OUTCOME_CONTRADICTION
    assert (conflict.other_lesson_id, conflict.other_lesson_version) == (None, None)
    assert conflict.affected_versions == ((record.lesson_id, 1),)
    assert conflict.severity is ConflictSeverity.HIGH
    assert conflict.evidence["failure_feedback_ids"] == ["feedback_0002", "feedback_0003", "feedback_0004"]


def test_deprecated_lessons_are_ignored(
    lessons: Lessons, lifecycle: LifecycleService, detector: ConflictDetectionService, lesson_draft: LessonDraft
) -> None:
    a = lessons.add(lesson_draft)
    lessons.add(slower(lesson_draft))
    lifecycle.transition_status(a.lesson_id, 1, S.DEPRECATED, reason="retired")
    assert detector.scan_all().created == []
    assert detector.detect_for_lesson(a.lesson_id).created == []


# ----------------------------------------------------------------- duplicate prevention
def test_repeated_detection_never_duplicates_conflicts(
    memory_db: MemoryDatabase,
    lessons: Lessons,
    detector: ConflictDetectionService,
    conflicts: ConflictRepository,
    lesson_draft: LessonDraft,
) -> None:
    a = lessons.add(lesson_draft)
    b = lessons.add(slower(lesson_draft))
    first = detector.detect_for_lesson(a.lesson_id)
    again_other_side = detector.detect_for_lesson(b.lesson_id)
    scan = detector.scan_all()
    assert len(first.created) == 1
    assert again_other_side.created == [] and scan.created == []
    assert [r.conflict_id for r in again_other_side.existing] == [first.created[0].conflict_id]
    assert [r.conflict_id for r in scan.existing] == [first.created[0].conflict_id]
    assert len(conflicts.list_conflicts()) == 1
    assert audit_types(memory_db).count(AuditEventType.CONFLICT_DETECTED.value) == 1


def test_closed_conflicts_are_not_reopened_or_duplicated_by_redetection(
    lessons: Lessons, detector: ConflictDetectionService, conflicts: ConflictRepository, lesson_draft: LessonDraft
) -> None:
    lessons.add(lesson_draft)
    b = lessons.add(slower(lesson_draft))
    conflict = detector.detect_for_lesson(b.lesson_id).created[0]
    conflicts.dismiss(conflict.conflict_id, notes="Different benchmark conditions; not a real contradiction.")
    report = detector.detect_for_lesson(b.lesson_id)
    assert report.created == []
    assert report.existing[0].status is CS.DISMISSED
    assert len(conflicts.list_conflicts()) == 1


def test_detection_rolls_back_with_caller_transaction(
    memory_db: MemoryDatabase, lessons: Lessons, detector: ConflictDetectionService, lesson_draft: LessonDraft
) -> None:
    lessons.add(lesson_draft)
    b = lessons.add(slower(lesson_draft))
    before = audit_types(memory_db)
    with memory_db.connection() as c:
        with pytest.raises(RuntimeError):
            with transaction(c):
                assert detector.detect_for_lesson(b.lesson_id, conn=c).created
                raise RuntimeError("abort")
        assert c.execute("SELECT count(*) FROM conflicts").fetchone()[0] == 0
    assert audit_types(memory_db) == before


# ----------------------------------------------------------------- version changes
def test_conflicts_follow_lesson_versions(
    lessons: Lessons,
    lesson_repo: LessonRepository,
    detector: ConflictDetectionService,
    conflicts: ConflictRepository,
    lesson_draft: LessonDraft,
) -> None:
    a = lessons.add(lesson_draft)
    b = lessons.add(slower(lesson_draft))
    old = detector.detect_for_lesson(b.lesson_id).created[0]

    # v2 of B withdraws the contradictory claim: no new conflict, the v1 conflict is superseded.
    lesson_repo.create_version(
        b.lesson_id,
        variant(lesson_draft, title="Index orders.customer_id slows read-heavy lookups (corrected)"),
        idempotency_key="b_v2",
        expected_current_version=1,
    )
    report = detector.detect_for_lesson(b.lesson_id)
    assert T.CONTRADICTORY_CLAIMS not in types(report.created)
    assert [r.conflict_id for r in report.superseded] == [old.conflict_id]
    stale = conflicts.get_conflict(old.conflict_id)
    assert stale.status is CS.OPEN and not stale.is_current
    assert old.conflict_id not in {r.conflict_id for r in conflicts.list_conflicts(current_only=True)}

    # v3 reintroduces it: a new conflict bound to v3, the v1 conflict stays as history.
    lesson_repo.create_version(b.lesson_id, slower(lesson_draft), idempotency_key="b_v3", expected_current_version=2)
    created = [r for r in detector.detect_for_lesson(b.lesson_id).created if r.conflict_type is T.CONTRADICTORY_CLAIMS]
    assert len(created) == 1
    assert created[0].conflict_id != old.conflict_id
    assert set(created[0].affected_versions) == {(a.lesson_id, 1), (b.lesson_id, 3)}
    assert created[0].is_current
    by_lesson = conflicts.list_conflicts(lesson_id=b.lesson_id, conflict_type=T.CONTRADICTORY_CLAIMS)
    assert {r.conflict_id for r in by_lesson} == {old.conflict_id, created[0].conflict_id}


def test_older_version_can_be_checked_explicitly(
    lessons: Lessons, lesson_repo: LessonRepository, detector: ConflictDetectionService, lesson_draft: LessonDraft
) -> None:
    lessons.add(lesson_draft)
    b = lessons.add(slower(lesson_draft))
    lesson_repo.create_version(
        b.lesson_id, variant(lesson_draft, title="Corrected"), idempotency_key="b_v2", expected_current_version=1
    )
    conflict = detector.detect_for_lesson(b.lesson_id, 1).created[0]
    assert (b.lesson_id, 1) in conflict.affected_versions
    assert not conflict.is_current


# ----------------------------------------------------------------- review workflow & audit
@pytest.fixture
def open_conflict(lessons: Lessons, detector: ConflictDetectionService, lesson_draft: LessonDraft):
    lessons.add(lesson_draft, S.VERIFIED)
    b = lessons.add(slower(lesson_draft), S.VERIFIED)
    return detector.detect_for_lesson(b.lesson_id).created[0]


def test_review_and_resolution_are_recorded_and_audited(
    conflicts: ConflictRepository, open_conflict
) -> None:
    cid = open_conflict.conflict_id
    reviewing = conflicts.start_review(cid, actor="reviewer_1", reason="Looking at both benchmarks")
    assert reviewing.status is CS.UNDER_REVIEW and reviewing.resolution is None
    resolved = conflicts.resolve(
        cid, R.PREFER_PRIMARY, notes="Primary lesson has independent evidence.", actor="reviewer_1",
        expected_status=CS.UNDER_REVIEW,
    )
    assert resolved.status is CS.RESOLVED
    assert resolved.resolution is R.PREFER_PRIMARY
    assert resolved.resolution_notes == "Primary lesson has independent evidence."
    assert resolved.resolved_by == "reviewer_1"
    assert resolved.resolved_at is not None and resolved.resolved_at >= resolved.detected_at
    assert not resolved.is_active

    history = conflicts.history(cid)
    assert [e.event_type for e in history] == [
        AuditEventType.CONFLICT_DETECTED,
        AuditEventType.CONFLICT_STATUS_CHANGED,
        AuditEventType.CONFLICT_RESOLVED,
    ]
    detected, review, resolution = history
    assert detected.actor == "member2_conflict_detector"
    assert detected.details["conflict_type"] == "CONTRADICTORY_CLAIMS"
    assert detected.details["severity"] == "CRITICAL"
    assert len(detected.details["affected_versions"]) == 2
    assert (detected.lesson_id, detected.lesson_version) == (open_conflict.lesson_id, open_conflict.lesson_version)
    assert review.details == {"from_status": "OPEN", "to_status": "UNDER_REVIEW"}
    assert resolution.details == {"from_status": "UNDER_REVIEW", "to_status": "RESOLVED", "resolution": "PREFER_PRIMARY"}
    assert resolution.reason == "Primary lesson has independent evidence."


def test_reopen_clears_resolution_and_dismiss_uses_false_positive(
    conflicts: ConflictRepository, open_conflict
) -> None:
    cid = open_conflict.conflict_id
    conflicts.resolve(cid, R.KEEP_BOTH_SCOPED, notes="Scopes differ in practice.")
    reopened = conflicts.reopen(cid, reason="New outcome evidence")
    assert reopened.status is CS.OPEN
    assert (reopened.resolution, reopened.resolution_notes, reopened.resolved_by, reopened.resolved_at) == (
        None, None, None, None,
    )
    dismissed = conflicts.dismiss(cid, notes="Lexical false positive.")
    assert dismissed.status is CS.DISMISSED and dismissed.resolution is R.FALSE_POSITIVE
    assert [e.event_type for e in conflicts.history(cid)][-3:] == [
        AuditEventType.CONFLICT_RESOLVED,
        AuditEventType.CONFLICT_STATUS_CHANGED,
        AuditEventType.CONFLICT_RESOLVED,
    ]


def test_invalid_review_operations_are_rejected(conflicts: ConflictRepository, open_conflict) -> None:
    cid = open_conflict.conflict_id
    with pytest.raises(MemoryValidationError):
        conflicts.resolve(cid, R.FALSE_POSITIVE, notes="use dismiss")
    with pytest.raises(MemoryValidationError):
        conflicts.resolve(cid, R.PREFER_OTHER, notes="  ")
    with pytest.raises(MemoryValidationError):
        conflicts.resolve(cid, "NOT_A_RESOLUTION", notes="bad")  # type: ignore[arg-type]
    with pytest.raises(MemoryConflictError) as exc:
        conflicts.resolve(cid, R.PREFER_OTHER, notes="stale view", expected_status=CS.UNDER_REVIEW)
    assert exc.value.code is ErrorCode.INVALID_STATE_TRANSITION
    with pytest.raises(MemoryConflictError) as exc:
        conflicts.reopen(cid, reason="already open")
    assert exc.value.code is ErrorCode.INVALID_STATE_TRANSITION
    conflicts.resolve(cid, R.PREFER_OTHER, notes="Other lesson is better supported.")
    for call in (
        lambda: conflicts.resolve(cid, R.PREFER_PRIMARY, notes="again"),
        lambda: conflicts.start_review(cid),
        lambda: conflicts.dismiss(cid, notes="again"),
    ):
        with pytest.raises(MemoryConflictError):
            call()
    with pytest.raises(MemoryNotFoundError):
        conflicts.get_conflict("conflict_missing")
    assert conflicts.get_conflict(cid).resolution is R.PREFER_OTHER


def test_resolution_never_changes_lesson_lifecycle(
    memory_db: MemoryDatabase,
    lesson_repo: LessonRepository,
    conflicts: ConflictRepository,
    open_conflict,
) -> None:
    before = {
        lid: lesson_repo.get_lesson(lid).lifecycle_status
        for lid in (open_conflict.lesson_id, open_conflict.other_lesson_id)
    }
    assert set(before.values()) == {S.VERIFIED}
    lifecycle_events = audit_types(memory_db).count(AuditEventType.LIFECYCLE_TRANSITION.value)
    conflicts.resolve(open_conflict.conflict_id, R.QUARANTINE_BOTH, notes="Both lessons need re-verification.")
    after = {lid: lesson_repo.get_lesson(lid).lifecycle_status for lid in before}
    assert after == before  # the decision is recorded, not applied
    assert audit_types(memory_db).count(AuditEventType.LIFECYCLE_TRANSITION.value) == lifecycle_events


def test_detection_never_changes_lesson_lifecycle(
    memory_db: MemoryDatabase, lessons: Lessons, lesson_repo: LessonRepository, detector: ConflictDetectionService,
    lesson_draft: LessonDraft,
) -> None:
    a = lessons.add(lesson_draft, S.VERIFIED)
    b = lessons.add(slower(lesson_draft), S.VERIFIED)
    lifecycle_events = audit_types(memory_db).count(AuditEventType.LIFECYCLE_TRANSITION.value)
    assert detector.scan_all().created
    assert {lesson_repo.get_lesson(x.lesson_id).lifecycle_status for x in (a, b)} == {S.VERIFIED}
    assert audit_types(memory_db).count(AuditEventType.LIFECYCLE_TRANSITION.value) == lifecycle_events


def test_list_filters(
    lessons: Lessons, detector: ConflictDetectionService, conflicts: ConflictRepository, lesson_draft: LessonDraft
) -> None:
    a = lessons.add(lesson_draft)
    b = lessons.add(slower(lesson_draft))
    c = lessons.add(variant(lesson_draft, title=lesson_draft.title + " (copy)"))
    detector.scan_all()
    all_conflicts = conflicts.list_conflicts()
    assert {r.conflict_type for r in all_conflicts} == {T.CONTRADICTORY_CLAIMS, T.DUPLICATE_LESSON}
    assert {r.conflict_type for r in conflicts.list_conflicts(lesson_id=c.lesson_id)} == {
        T.CONTRADICTORY_CLAIMS, T.DUPLICATE_LESSON,
    }
    for record in conflicts.list_conflicts(lesson_id=a.lesson_id):
        assert a.lesson_id in (record.lesson_id, record.other_lesson_id)
    duplicates = conflicts.list_conflicts(conflict_type=T.DUPLICATE_LESSON)
    assert {duplicates[0].lesson_id, duplicates[0].other_lesson_id} == {a.lesson_id, c.lesson_id}
    conflicts.dismiss(duplicates[0].conflict_id, notes="Intentional copy for testing.")
    assert len(conflicts.list_conflicts(status=CS.DISMISSED)) == 1
    assert len(conflicts.list_conflicts(status=CS.OPEN)) == len(all_conflicts) - 1
    assert b.lesson_id in {r.other_lesson_id for r in conflicts.list_conflicts(lesson_id=b.lesson_id)} | {
        r.lesson_id for r in conflicts.list_conflicts(lesson_id=b.lesson_id)
    }
    with pytest.raises(MemoryValidationError):
        conflicts.list_conflicts(limit=0)


def test_conflict_audit_is_append_only(memory_db: MemoryDatabase, open_conflict) -> None:
    import sqlite3

    with memory_db.connection() as c:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            c.execute("DELETE FROM audit_events WHERE entity_id = ?", (open_conflict.conflict_id,))
    assert AuditRepository(memory_db).events_for_entity(AuditEntityType.CONFLICT, open_conflict.conflict_id)


# ----------------------------------------------------------------- regressions (API audit findings)
def test_review_and_reopen_record_correlation_ids(conflicts: ConflictRepository, open_conflict) -> None:
    cid = open_conflict.conflict_id
    conflicts.start_review(cid, reason="checking", correlation_id="corr_review_1")
    conflicts.resolve(cid, R.PREFER_PRIMARY, notes="decided", correlation_id="corr_resolve_1")
    conflicts.reopen(cid, reason="new evidence", correlation_id="corr_reopen_1")
    assert [(e.event_type, e.correlation_id) for e in conflicts.history(cid)][1:] == [
        (AuditEventType.CONFLICT_STATUS_CHANGED, "corr_review_1"),
        (AuditEventType.CONFLICT_RESOLVED, "corr_resolve_1"),
        (AuditEventType.CONFLICT_STATUS_CHANGED, "corr_reopen_1"),
    ]


def _finding(conflict_type: ConflictType, lesson: tuple[str, int], other: tuple[str, int]):
    from backend.app.memory.conflicts import ConflictFinding

    return ConflictFinding(conflict_type, ConflictSeverity.LOW, lesson, other, "Regression fixture conflict.", {})


def test_current_only_applies_limit_after_filtering(
    lessons: Lessons, lesson_repo: LessonRepository, conflicts: ConflictRepository, lesson_draft: LessonDraft
) -> None:
    a = lessons.add(lesson_draft)
    b = lessons.add(variant(lesson_draft, title="Lesson B"))
    c = lessons.add(variant(lesson_draft, title="Lesson C"))
    current = conflicts.record_finding(_finding(T.CONTRADICTORY_CLAIMS, (a.lesson_id, 1), (b.lesson_id, 1))).record
    # Newer conflicts on C v1, which then stops being current: they sort before the current one.
    for conflict_type in (T.CONTRADICTORY_ACTIONS, T.DUPLICATE_LESSON, T.OVERLAPPING_SCOPE, T.VERIFICATION_DISAGREEMENT):
        conflicts.record_finding(_finding(conflict_type, (a.lesson_id, 1), (c.lesson_id, 1)))
    lesson_repo.create_version(c.lesson_id, variant(lesson_draft, title="Lesson C v2"), idempotency_key="c2",
                               expected_current_version=1)

    assert len(conflicts.list_conflicts(limit=1)) == 1
    assert conflicts.list_conflicts(limit=1)[0].is_current is False  # newest overall is stale
    only = conflicts.list_conflicts(current_only=True, limit=1)
    assert [r.conflict_id for r in only] == [current.conflict_id]  # previously: [] (filtered after LIMIT)
    assert [r.conflict_id for r in conflicts.list_conflicts(current_only=True, limit=3)] == [current.conflict_id]
    assert all(r.is_current for r in conflicts.list_conflicts(current_only=True))
    with_filters = conflicts.list_conflicts(current_only=True, lesson_id=a.lesson_id, status=CS.OPEN, limit=1)
    assert [r.conflict_id for r in with_filters] == [current.conflict_id]


def test_superseded_conflicts_are_not_capped(
    memory_db: MemoryDatabase,
    lessons: Lessons,
    detector: ConflictDetectionService,
    conflicts: ConflictRepository,
    lesson_draft: LessonDraft,
) -> None:
    a = lessons.add(lesson_draft)
    b = lessons.add(variant(lesson_draft, title="Lesson B"))
    stale_versions = range(2, 172)  # 170 non-current versions of B x 6 types = 1020 conflicts
    types_ = list(ConflictType)
    with memory_db.connection() as c:
        columns = [r[1] for r in c.execute("PRAGMA table_info(lesson_versions)")]
        select = ", ".join(
            "?" if col in ("version", "idempotency_key") else ("NULL" if col == "supersedes_version" else col)
            for col in columns
        )
        with transaction(c):
            for version in stale_versions:
                c.execute(
                    f"INSERT INTO lesson_versions({', '.join(columns)}) SELECT {select} FROM lesson_versions "
                    "WHERE lesson_id = ? AND version = 1",
                    [
                        *(
                            v
                            for col in columns
                            for v in ((version,) if col == "version" else (f"stale_{version}",) if col == "idempotency_key" else ())
                        ),
                        b.lesson_id,
                    ],
                )
            now = "2026-12-24T12:00:00.000000Z"
            c.executemany(
                "INSERT INTO conflicts(conflict_id, lesson_id, lesson_version, other_lesson_id, other_lesson_version, "
                "conflict_type, status, severity, description, detected_by, detected_at, updated_at) "
                "VALUES (?, ?, 1, ?, ?, ?, 'OPEN', 'LOW', 'Bulk regression conflict.', 'test', ?, ?)",
                [
                    (f"conflict_bulk_{version}_{i}", a.lesson_id, b.lesson_id, version, t.value, now, now)
                    for version in stale_versions
                    for i, t in enumerate(types_)
                ],
            )
    expected = len(stale_versions) * len(types_)
    assert expected > 1000
    assert len(conflicts.list_superseded()) == expected
    assert len(conflicts.list_superseded(lesson_id=b.lesson_id)) == expected
    assert len(detector.detect_for_lesson(a.lesson_id).superseded) == expected  # previously capped at 1000
    assert len(detector.scan_all().superseded) == expected


def test_list_superseded_excludes_closed_and_current_conflicts(
    lessons: Lessons, lesson_repo: LessonRepository, conflicts: ConflictRepository, lesson_draft: LessonDraft
) -> None:
    a = lessons.add(lesson_draft)
    b = lessons.add(variant(lesson_draft, title="Lesson B"))
    c = lessons.add(variant(lesson_draft, title="Lesson C"))
    current = conflicts.record_finding(_finding(T.CONTRADICTORY_CLAIMS, (a.lesson_id, 1), (b.lesson_id, 1))).record
    stale_open = conflicts.record_finding(_finding(T.CONTRADICTORY_CLAIMS, (a.lesson_id, 1), (c.lesson_id, 1))).record
    stale_closed = conflicts.record_finding(_finding(T.DUPLICATE_LESSON, (a.lesson_id, 1), (c.lesson_id, 1))).record
    conflicts.dismiss(stale_closed.conflict_id, notes="not a duplicate")
    lesson_repo.create_version(c.lesson_id, variant(lesson_draft, title="Lesson C v2"), idempotency_key="c2",
                               expected_current_version=1)
    superseded = [r.conflict_id for r in conflicts.list_superseded()]
    assert superseded == [stale_open.conflict_id]
    assert current.conflict_id not in superseded
    assert conflicts.list_superseded(lesson_id=b.lesson_id) == []
