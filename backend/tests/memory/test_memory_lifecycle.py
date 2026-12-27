"""Lesson lifecycle: transitions, verification application, idempotency, audit, rollback."""

from __future__ import annotations

import threading
from typing import Any

import pytest

from backend.app.adapters.memory.fake_memory_client import FakeMemoryAdapter
from backend.app.contracts.enums import (
    FINAL_LIFECYCLE_STATUSES,
    ClaimVerdict,
    LessonLifecycleStatus,
    LifecycleRecommendation,
    ProviderMode,
)
from backend.app.contracts.errors import ErrorCode
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.verification import VerificationReport
from backend.app.memory.db import (
    MemoryConflictError,
    MemoryDatabase,
    MemoryNotFoundError,
    MemoryValidationError,
    transaction,
)
from backend.app.memory.enums import AuditEventType
from backend.app.memory.lifecycle import (
    ALLOWED_TRANSITIONS,
    DEFAULT_POLICY_VERSION,
    MANUAL_TARGETS,
    VERIFICATION_TARGETS,
    LifecycleService,
    TransitionDriver,
    policy_version_from_env,
    resolve_verification_status,
    transition_error,
)
from backend.app.memory.lifecycle import service as service_module
from backend.app.ports.base import PortConflictError, PortNotFoundError, PortValidationError
from backend.tests.memory.memory_seed import load_fixture, make_report

S = LessonLifecycleStatus
R = LifecycleRecommendation
V = ClaimVerdict


# ----------------------------------------------------------------- helpers
def _count(db: MemoryDatabase, sql: str, params: tuple = ()) -> int:
    with db.connection() as c:
        return int(c.execute(sql, params).fetchone()[0])


def _refs(db: MemoryDatabase) -> list[tuple[str, str, str | None]]:
    with db.connection() as c:
        return [
            (r["verification_id"], r["disposition"], r["applied_status"])
            for r in c.execute("SELECT * FROM verification_references ORDER BY received_at, verification_id")
        ]


def _revised(draft: LessonDraft, n: int) -> LessonDraft:
    data = draft.model_dump(mode="json")
    data["title"] = f"Revision {n}: {draft.title}"[:160]
    return LessonDraft.model_validate(data)


@pytest.fixture
def lifecycle(memory_db, clock, lesson_repo) -> LifecycleService:
    return LifecycleService(memory_db, clock=clock, lessons=lesson_repo)


@pytest.fixture
def candidate(lesson_repo, lesson_draft) -> LessonRecord:
    return lesson_repo.publish_candidate(lesson_draft, "idem_lifecycle_candidate").record


# Recommendation x verdict scenarios (claim_003 is IMPORTANT, the rest CRITICAL).
SCENARIOS: list[tuple[str, R, dict[str, V]]] = [
    ("verified_all_supported", R.VERIFIED, {}),
    ("verified_noncritical_insufficient", R.VERIFIED, {"claim_003": V.INSUFFICIENT_EVIDENCE}),
    ("verified_critical_insufficient", R.VERIFIED, {"claim_001": V.INSUFFICIENT_EVIDENCE}),
    ("verified_contradicted", R.VERIFIED, {"claim_002": V.CONTRADICTED}),
    ("verified_contradicted_and_insufficient", R.VERIFIED,
     {"claim_002": V.CONTRADICTED, "claim_003": V.INSUFFICIENT_EVIDENCE}),
    ("conditional_supported", R.CONDITIONAL, {}),
    ("conditional_insufficient", R.CONDITIONAL, {"claim_001": V.INSUFFICIENT_EVIDENCE}),
    ("conditional_contradicted", R.CONDITIONAL, {"claim_004": V.CONTRADICTED}),
    ("needs_review", R.NEEDS_REVIEW, {}),
    ("quarantined", R.QUARANTINED, {}),
    ("quarantined_all_contradicted", R.QUARANTINED, {c: V.CONTRADICTED for c in
                                                     ("claim_001", "claim_002", "claim_003", "claim_004")}),
]
EXPECTED = {
    "verified_all_supported": S.VERIFIED,
    "verified_noncritical_insufficient": S.CONDITIONAL,
    "verified_critical_insufficient": S.CONDITIONAL,
    "verified_contradicted": S.NEEDS_REVIEW,
    "verified_contradicted_and_insufficient": S.NEEDS_REVIEW,
    "conditional_supported": S.CONDITIONAL,
    "conditional_insufficient": S.CONDITIONAL,
    "conditional_contradicted": S.NEEDS_REVIEW,
    "needs_review": S.NEEDS_REVIEW,
    "quarantined": S.QUARANTINED,
    "quarantined_all_contradicted": S.QUARANTINED,
}


# ======================================================== pure transition rules
@pytest.mark.parametrize("name,recommendation,verdicts", SCENARIOS, ids=[s[0] for s in SCENARIOS])
def test_mapping_matches_member1_fake_adapter(lesson_draft, name, recommendation, verdicts) -> None:
    fake = FakeMemoryAdapter()
    seeded = fake.seed_lesson(lesson_draft, lesson_id="lesson_fake_oracle", lifecycle_status=S.CANDIDATE)
    report = make_report(seeded, recommendation=recommendation, verdicts=verdicts)
    fake_status = fake.apply_verification_report(report).lifecycle_status
    ours = resolve_verification_status(
        recommendation, {a.claim_id: a.verdict for a in report.claim_assessments}, lesson_draft.claims
    )
    assert ours is fake_status is EXPECTED[name]


def test_transition_table_is_consistent() -> None:
    assert set(ALLOWED_TRANSITIONS) == set(S)
    assert ALLOWED_TRANSITIONS[S.DEPRECATED] == frozenset()
    assert VERIFICATION_TARGETS <= FINAL_LIFECYCLE_STATUSES
    assert S.VERIFIED not in MANUAL_TARGETS and S.CONDITIONAL not in MANUAL_TARGETS
    for current in S:
        for target in S:
            for driver in TransitionDriver:
                if transition_error(current, target, driver) is None:
                    assert target in ALLOWED_TRANSITIONS[current]


@pytest.mark.parametrize(
    "current,target,driver,allowed",
    [
        (S.CANDIDATE, S.VERIFIED, TransitionDriver.VERIFICATION, True),
        (S.CANDIDATE, S.VERIFIED, TransitionDriver.MANUAL, False),
        (S.CANDIDATE, S.CONDITIONAL, TransitionDriver.MANUAL, False),
        (S.CANDIDATE, S.VERIFYING, TransitionDriver.MANUAL, True),
        (S.VERIFYING, S.CANDIDATE, TransitionDriver.MANUAL, True),
        (S.NEEDS_REVIEW, S.CANDIDATE, TransitionDriver.MANUAL, False),
        (S.VERIFIED, S.VERIFIED, TransitionDriver.VERIFICATION, True),
        (S.VERIFIED, S.VERIFIED, TransitionDriver.MANUAL, False),
        (S.VERIFIED, S.DEPRECATED, TransitionDriver.MANUAL, True),
        (S.VERIFIED, S.DEPRECATED, TransitionDriver.VERIFICATION, False),
        (S.QUARANTINED, S.VERIFIED, TransitionDriver.VERIFICATION, False),
        (S.QUARANTINED, S.NEEDS_REVIEW, TransitionDriver.MANUAL, True),
        (S.DEPRECATED, S.NEEDS_REVIEW, TransitionDriver.MANUAL, False),
        (S.DEPRECATED, S.VERIFIED, TransitionDriver.VERIFICATION, False),
    ],
)
def test_specific_transitions(current, target, driver, allowed) -> None:
    assert (transition_error(current, target, driver) is None) is allowed


# ================================================== applying verification
@pytest.mark.parametrize("name,recommendation,verdicts", SCENARIOS, ids=[s[0] for s in SCENARIOS])
def test_apply_report_end_to_end_matches_fake(lifecycle, candidate, memory_db, name, recommendation, verdicts) -> None:
    report = make_report(candidate, recommendation=recommendation, verdicts=verdicts)
    updated = lifecycle.apply_verification_report(report)
    assert updated.lifecycle_status is EXPECTED[name]
    # What Member 1's SharedVerificationPipeline checks after apply_verification_report:
    assert updated.lesson_id == candidate.lesson_id and updated.version == candidate.version
    assert updated.lifecycle_status in FINAL_LIFECYCLE_STATUSES
    assert updated.verification_id == report.verification_id
    assert updated.verification_policy_version == DEFAULT_POLICY_VERSION
    assert updated.draft == candidate.draft
    assert updated.updated_at > candidate.updated_at
    assert _refs(memory_db) == [(report.verification_id, "APPLIED", EXPECTED[name].value)]


def test_apply_audits_verification_and_transition(lifecycle, candidate, audit_repo) -> None:
    report = make_report(candidate)
    lifecycle.apply_verification_report(report, correlation_id="corr_verify")
    events = audit_repo.events_for_lesson(candidate.lesson_id)
    assert [e.event_type for e in events] == [
        AuditEventType.CANDIDATE_PUBLISHED,
        AuditEventType.VERIFICATION_APPLIED,
        AuditEventType.LIFECYCLE_TRANSITION,
    ]
    transition = events[-1]
    assert (transition.from_status, transition.to_status) == (S.CANDIDATE, S.VERIFIED)
    assert transition.details == {"driver": "VERIFICATION", "verification_id": report.verification_id}
    assert transition.correlation_id == "corr_verify"
    assert events[1].details["is_simulated"] is True and events[1].details["supported"] == 4


def test_live_report_is_stored_unsimulated(lifecycle, candidate, memory_db) -> None:
    lifecycle.apply_verification_report(make_report(candidate, live=True))
    with memory_db.connection() as c:
        row = c.execute("SELECT verifier_mode, is_simulated FROM verification_references").fetchone()
    assert (row[0], row[1]) == ("LIVE", 0)


# ====================================================== invalid reports
def test_unknown_lesson_is_not_found_and_audited(lifecycle, candidate, memory_db, audit_repo) -> None:
    report = make_report(candidate, lesson_id="lesson_unknown_001")
    with pytest.raises(MemoryNotFoundError) as info:
        lifecycle.apply_verification_report(report)
    assert isinstance(info.value, PortNotFoundError) and info.value.code is ErrorCode.INVALID_REQUEST
    assert _refs(memory_db) == []
    rejected = audit_repo.events_for_lesson("lesson_unknown_001")
    assert [e.event_type for e in rejected] == [AuditEventType.VERIFICATION_REJECTED]
    assert rejected[0].details["error_code"] == "INVALID_REQUEST"


def test_stale_lesson_version_is_rejected(lifecycle, lesson_repo, candidate, lesson_draft, memory_db) -> None:
    lesson_repo.create_version(candidate.lesson_id, _revised(lesson_draft, 2), idempotency_key="idem_lc_v2",
                               expected_current_version=1)
    with pytest.raises(MemoryConflictError) as info:
        lifecycle.apply_verification_report(make_report(candidate, version=1))
    assert info.value.code is ErrorCode.VERIFICATION_SCOPE_MISMATCH
    assert _refs(memory_db) == [("ver_test_001", "REJECTED_STALE", None)]
    assert lesson_repo.get_lesson(candidate.lesson_id, 1).lifecycle_status is S.CANDIDATE


def test_nonexistent_version_is_rejected_without_reference(lifecycle, candidate, memory_db) -> None:
    with pytest.raises(MemoryConflictError) as info:
        lifecycle.apply_verification_report(make_report(candidate, version=5))
    assert info.value.code is ErrorCode.VERIFICATION_SCOPE_MISMATCH
    assert _refs(memory_db) == []


def test_policy_mismatch_is_rejected(lifecycle, lesson_repo, candidate, memory_db) -> None:
    with pytest.raises(MemoryConflictError) as info:
        lifecycle.apply_verification_report(make_report(candidate, policy="verification-policy-2025.9"))
    assert isinstance(info.value, PortConflictError) and info.value.code is ErrorCode.VERIFICATION_FAILED
    assert _refs(memory_db) == [("ver_test_001", "REJECTED_STALE", None)]
    assert lesson_repo.get_lesson(candidate.lesson_id).lifecycle_status is S.CANDIDATE


def test_custom_policy_version_is_enforced(memory_db, clock, lesson_repo, candidate) -> None:
    service = LifecycleService(memory_db, policy_version="policy-2027.1", clock=clock, lessons=lesson_repo)
    with pytest.raises(MemoryConflictError):
        service.apply_verification_report(make_report(candidate))
    ok = service.apply_verification_report(make_report(candidate, verification_id="ver_p27", policy="policy-2027.1"))
    assert ok.verification_policy_version == "policy-2027.1"


@pytest.mark.parametrize(
    "claim_ids",
    [
        ["claim_001", "claim_002", "claim_003"],  # missing
        ["claim_001", "claim_002", "claim_003", "claim_004", "claim_999"],  # extra
        ["claim_001", "claim_002", "claim_003", "claim_999"],  # swapped
    ],
    ids=["missing", "extra", "swapped"],
)
def test_claim_coverage_mismatch_is_rejected(lifecycle, lesson_repo, candidate, memory_db, claim_ids) -> None:
    with pytest.raises(MemoryConflictError) as info:
        lifecycle.apply_verification_report(make_report(candidate, claim_ids=claim_ids))
    assert info.value.code is ErrorCode.VERIFICATION_SCOPE_MISMATCH
    assert "exactly once" in info.value.message
    assert _refs(memory_db) == [("ver_test_001", "REJECTED_INVALID", None)]
    assert lesson_repo.get_lesson(candidate.lesson_id).lifecycle_status is S.CANDIDATE


def test_duplicate_claim_assessments_are_invalid(lifecycle, candidate, memory_db) -> None:
    report = make_report(candidate)
    duplicated = report.model_copy(
        update={"claim_assessments": [*report.claim_assessments, report.claim_assessments[0]]}
    )  # model_copy bypasses the contract validator; memory must still refuse it
    with pytest.raises(MemoryValidationError) as info:
        lifecycle.apply_verification_report(duplicated)
    assert isinstance(info.value, PortValidationError)
    assert _refs(memory_db) == []


def test_non_report_input_is_invalid(lifecycle, candidate) -> None:
    with pytest.raises(MemoryValidationError):
        lifecycle.apply_verification_report(make_report(candidate).model_dump())  # type: ignore[arg-type]


def test_simulated_reports_can_be_refused(memory_db, clock, lesson_repo, candidate) -> None:
    strict = LifecycleService(memory_db, accept_simulated_reports=False, clock=clock, lessons=lesson_repo)
    with pytest.raises(MemoryConflictError) as info:
        strict.apply_verification_report(make_report(candidate))
    assert info.value.code is ErrorCode.VERIFICATION_FAILED
    assert strict.apply_verification_report(make_report(candidate, verification_id="ver_live", live=True)) \
        .lifecycle_status is S.VERIFIED


# ======================================================= idempotency
def test_identical_report_replay_is_idempotent(lifecycle, candidate, memory_db) -> None:
    report = make_report(candidate, recommendation=R.CONDITIONAL)
    first = lifecycle.apply_verification_report(report)
    audits = _count(memory_db, "SELECT COUNT(*) FROM audit_events")
    second = lifecycle.apply_verification_report(report)
    assert second == first
    assert len(_refs(memory_db)) == 1
    assert _count(memory_db, "SELECT COUNT(*) FROM audit_events") == audits


def test_replay_returns_current_state_of_that_version(lifecycle, candidate) -> None:
    report = make_report(candidate)
    lifecycle.apply_verification_report(report)
    lifecycle.transition_status(candidate.lesson_id, 1, S.DEPRECATED, reason="superseded by runbook v3")
    assert lifecycle.apply_verification_report(report).lifecycle_status is S.DEPRECATED


def test_reused_verification_id_with_different_content_conflicts(lifecycle, lesson_repo, candidate) -> None:
    lifecycle.apply_verification_report(make_report(candidate))
    altered = make_report(candidate, recommendation=R.QUARANTINED)
    with pytest.raises(MemoryConflictError) as info:
        lifecycle.apply_verification_report(altered)
    assert info.value.code is ErrorCode.VERIFICATION_FAILED
    assert lesson_repo.get_lesson(candidate.lesson_id).lifecycle_status is S.VERIFIED


def test_rejected_report_replay_repeats_rejection_without_new_rows(lifecycle, candidate, memory_db) -> None:
    report = make_report(candidate, policy="verification-policy-old")
    with pytest.raises(MemoryConflictError) as first:
        lifecycle.apply_verification_report(report)
    audits = _count(memory_db, "SELECT COUNT(*) FROM audit_events")
    with pytest.raises(MemoryConflictError) as second:
        lifecycle.apply_verification_report(report)
    assert first.value.code is second.value.code is ErrorCode.VERIFICATION_FAILED
    assert len(_refs(memory_db)) == 1
    assert _count(memory_db, "SELECT COUNT(*) FROM audit_events") == audits


def test_reverification_with_new_report(lifecycle, candidate, audit_repo) -> None:
    lifecycle.apply_verification_report(make_report(candidate, verification_id="ver_first"))
    again = lifecycle.apply_verification_report(
        make_report(candidate, verification_id="ver_second", verdicts={"claim_003": V.INSUFFICIENT_EVIDENCE})
    )
    assert again.lifecycle_status is S.CONDITIONAL and again.verification_id == "ver_second"
    history = lifecycle.lifecycle_history(candidate.lesson_id)
    assert [(e.from_status, e.to_status) for e in history] == [(S.CANDIDATE, S.VERIFIED), (S.VERIFIED, S.CONDITIONAL)]


# ================================================ transitions via service
def test_report_cannot_revive_quarantined_or_deprecated(lifecycle, lesson_repo, candidate, memory_db) -> None:
    lifecycle.apply_verification_report(make_report(candidate, verification_id="ver_q", recommendation=R.QUARANTINED))
    with pytest.raises(MemoryConflictError) as info:
        lifecycle.apply_verification_report(make_report(candidate, verification_id="ver_revive"))
    assert info.value.code is ErrorCode.INVALID_STATE_TRANSITION
    assert ("ver_revive", "REJECTED_INVALID", None) in _refs(memory_db)
    assert lesson_repo.get_lesson(candidate.lesson_id).lifecycle_status is S.QUARANTINED
    with pytest.raises(MemoryConflictError) as replay:
        lifecycle.apply_verification_report(make_report(candidate, verification_id="ver_revive"))
    assert replay.value.code is ErrorCode.INVALID_STATE_TRANSITION

    # Controlled path: release for review, then re-verify.
    lifecycle.transition_status(candidate.lesson_id, 1, S.NEEDS_REVIEW, reason="false positive quarantine")
    assert lifecycle.apply_verification_report(make_report(candidate, verification_id="ver_after_review")) \
        .lifecycle_status is S.VERIFIED
    lifecycle.transition_status(candidate.lesson_id, 1, S.DEPRECATED, reason="engine version retired")
    with pytest.raises(MemoryConflictError) as dep:
        lifecycle.apply_verification_report(make_report(candidate, verification_id="ver_after_deprecation"))
    assert dep.value.code is ErrorCode.INVALID_STATE_TRANSITION


def test_manual_verifying_round_trip(lifecycle, candidate) -> None:
    verifying = lifecycle.transition_status(candidate.lesson_id, 1, S.VERIFYING, reason="verification started")
    assert verifying.lifecycle_status is S.VERIFYING
    back = lifecycle.transition_status(candidate.lesson_id, 1, S.CANDIDATE, reason="verifier timed out")
    assert back.lifecycle_status is S.CANDIDATE
    lifecycle.transition_status(candidate.lesson_id, 1, S.VERIFYING, reason="retry verification")
    assert lifecycle.apply_verification_report(make_report(candidate)).lifecycle_status is S.VERIFIED


@pytest.mark.parametrize("target", [S.VERIFIED, S.CONDITIONAL])
def test_manual_transition_cannot_grant_trust(lifecycle, candidate, target) -> None:
    with pytest.raises(MemoryConflictError) as info:
        lifecycle.transition_status(candidate.lesson_id, 1, target, reason="trust me")
    assert info.value.code is ErrorCode.INVALID_STATE_TRANSITION


def test_manual_transition_guards(lifecycle, lesson_repo, candidate, lesson_draft) -> None:
    with pytest.raises(MemoryConflictError):  # same status
        lifecycle.transition_status(candidate.lesson_id, 1, S.CANDIDATE, reason="noop")
    lifecycle.transition_status(candidate.lesson_id, 1, S.NEEDS_REVIEW, reason="manual review requested")
    with pytest.raises(MemoryConflictError):  # CANDIDATE only from VERIFYING
        lifecycle.transition_status(candidate.lesson_id, 1, S.CANDIDATE, reason="back")
    with pytest.raises(MemoryConflictError, match="expected"):
        lifecycle.transition_status(candidate.lesson_id, 1, S.DEPRECATED, reason="x", expected_status=S.VERIFIED)
    for bad_reason in ("", "   ", "r" * 2001):
        with pytest.raises(MemoryValidationError):
            lifecycle.transition_status(candidate.lesson_id, 1, S.DEPRECATED, reason=bad_reason)
    with pytest.raises(MemoryValidationError):
        lifecycle.transition_status(candidate.lesson_id, 1, "PROMOTED", reason="x")  # type: ignore[arg-type]
    with pytest.raises(MemoryNotFoundError):
        lifecycle.transition_status("lesson_missing", 1, S.DEPRECATED, reason="x")
    lesson_repo.create_version(candidate.lesson_id, _revised(lesson_draft, 2), idempotency_key="idem_lc_guard_v2",
                               expected_current_version=1)
    with pytest.raises(MemoryConflictError, match="current lesson version"):
        lifecycle.transition_status(candidate.lesson_id, 1, S.VERIFYING, reason="old version")
    # Superseded versions can still be deprecated.
    assert lifecycle.transition_status(candidate.lesson_id, 1, S.DEPRECATED, reason="superseded") \
        .lifecycle_status is S.DEPRECATED
    with pytest.raises(MemoryConflictError):  # terminal
        lifecycle.transition_status(candidate.lesson_id, 1, S.NEEDS_REVIEW, reason="undo")


def test_every_lifecycle_change_is_audited_as_a_chain(lifecycle, lesson_repo, candidate) -> None:
    lifecycle.transition_status(candidate.lesson_id, 1, S.VERIFYING, reason="start", actor="orchestrator")
    lifecycle.apply_verification_report(make_report(candidate, verification_id="ver_a"))
    lifecycle.apply_verification_report(make_report(candidate, verification_id="ver_b", recommendation=R.QUARANTINED))
    with pytest.raises(MemoryConflictError):
        lifecycle.apply_verification_report(make_report(candidate, verification_id="ver_c"))  # rejected: no change
    lifecycle.transition_status(candidate.lesson_id, 1, S.NEEDS_REVIEW, reason="reviewer released", actor="reviewer_1")
    lifecycle.transition_status(candidate.lesson_id, 1, S.DEPRECATED, reason="retired")

    history = lifecycle.lifecycle_history(candidate.lesson_id)
    chain = [(e.from_status, e.to_status) for e in history]
    assert chain == [
        (S.CANDIDATE, S.VERIFYING),
        (S.VERIFYING, S.VERIFIED),
        (S.VERIFIED, S.QUARANTINED),
        (S.QUARANTINED, S.NEEDS_REVIEW),
        (S.NEEDS_REVIEW, S.DEPRECATED),
    ]
    assert all(prev.to_status is nxt.from_status for prev, nxt in zip(history, history[1:]))
    assert [e.details["driver"] for e in history] == ["MANUAL", "VERIFICATION", "VERIFICATION", "MANUAL", "MANUAL"]
    assert history[0].actor == "orchestrator" and history[3].actor == "reviewer_1"
    assert lesson_repo.get_lesson(candidate.lesson_id).lifecycle_status is history[-1].to_status


def test_concurrent_reports_are_serialised(memory_db, lesson_repo, candidate) -> None:
    errors: list[Exception] = []
    barrier = threading.Barrier(2)

    def worker(vid: str, rec: R) -> None:
        service = LifecycleService(memory_db)
        barrier.wait()
        try:
            service.apply_verification_report(make_report(candidate, verification_id=vid, recommendation=rec))
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=("ver_t1", R.VERIFIED)),
               threading.Thread(target=worker, args=("ver_t2", R.CONDITIONAL))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    history = LifecycleService(memory_db).lifecycle_history(candidate.lesson_id)
    assert len(history) == 2
    assert history[0].from_status is S.CANDIDATE and history[1].from_status is history[0].to_status
    assert lesson_repo.get_lesson(candidate.lesson_id).lifecycle_status is history[1].to_status


# ================================================================ rollback
def test_failure_during_apply_rolls_back(lifecycle, lesson_repo, candidate, memory_db, monkeypatch) -> None:
    audits_before = _count(memory_db, "SELECT COUNT(*) FROM audit_events")
    calls = {"n": 0}
    real = service_module.append_audit_event

    def fail_on_second(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:  # after VERIFICATION_APPLIED, during LIFECYCLE_TRANSITION
            raise RuntimeError("audit store failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(service_module, "append_audit_event", fail_on_second)
    with pytest.raises(RuntimeError):
        lifecycle.apply_verification_report(make_report(candidate))
    monkeypatch.undo()
    assert lesson_repo.get_lesson(candidate.lesson_id) == candidate
    assert _refs(memory_db) == []
    assert _count(memory_db, "SELECT COUNT(*) FROM audit_events") == audits_before
    assert lifecycle.apply_verification_report(make_report(candidate)).lifecycle_status is S.VERIFIED


def test_apply_joins_caller_transaction(lifecycle, lesson_repo, candidate, memory_db) -> None:
    conn = memory_db.connect()
    try:
        with pytest.raises(RuntimeError):
            with transaction(conn):
                assert lifecycle.apply_verification_report(make_report(candidate), conn=conn) \
                    .lifecycle_status is S.VERIFIED
                raise RuntimeError("caller aborted")
    finally:
        conn.close()
    assert lesson_repo.get_lesson(candidate.lesson_id).lifecycle_status is S.CANDIDATE
    assert _refs(memory_db) == []


def test_failed_manual_transition_rolls_back(lifecycle, lesson_repo, candidate, monkeypatch) -> None:
    monkeypatch.setattr(service_module, "append_audit_event", lambda *a, **k: (_ for _ in ()).throw(RuntimeError()))
    with pytest.raises(RuntimeError):
        lifecycle.transition_status(candidate.lesson_id, 1, S.DEPRECATED, reason="retire")
    monkeypatch.undo()
    assert lesson_repo.get_lesson(candidate.lesson_id).lifecycle_status is S.CANDIDATE
    assert lifecycle.lifecycle_history(candidate.lesson_id) == []


# ============================================================ configuration
def test_policy_version_from_env(memory_db) -> None:
    assert policy_version_from_env({}) == DEFAULT_POLICY_VERSION
    assert policy_version_from_env({"VERIFICATION_POLICY_VERSION": " policy-x "}) == "policy-x"
    with pytest.raises(MemoryValidationError):
        policy_version_from_env({"VERIFICATION_POLICY_VERSION": "p" * 65})
    with pytest.raises(MemoryValidationError):
        LifecycleService(memory_db, policy_version="")
