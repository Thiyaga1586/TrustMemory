"""Trust and freshness: levels, decay, missing evidence, outcome influence, service wiring."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from backend.app.contracts.enums import (
    ClaimCriticality,
    ClaimVerdict,
    LessonLifecycleStatus,
    LifecycleRecommendation,
    OutcomeType,
    SourceType,
)
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.retrieval import OutcomeFeedback
from backend.app.memory.db import MemoryDatabase, MemoryNotFoundError
from backend.app.memory.enums import MemoryTier
from backend.app.memory.lifecycle import LifecycleService, OutcomeRepository
from backend.app.memory.repositories import LessonRepository
from backend.app.memory.trust import (
    ClaimInput,
    FreshnessAnchor,
    FreshnessLevel,
    OutcomeInput,
    TrustInputs,
    TrustLevel,
    TrustPolicy,
    TrustService,
    VerificationInput,
    assess_trust,
    decay,
)
from backend.tests.memory.memory_seed import load_fixture, make_report

S = LessonLifecycleStatus
C = ClaimCriticality
V = ClaimVerdict
O = OutcomeType  # noqa: E741

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
CLAIMS = (
    ClaimInput("c1", C.CRITICAL),
    ClaimInput("c2", C.CRITICAL),
    ClaimInput("c3", C.IMPORTANT),
    ClaimInput("c4", C.INFORMATIONAL),
)


# ----------------------------------------------------------------- pure-model helpers
def verification(
    *, verdicts: dict[str, V] | None = None, simulated: bool = False, age: float = 0.0, runs: int = 1
) -> VerificationInput:
    base = {claim.claim_id: V.SUPPORTED for claim in CLAIMS}
    base.update(verdicts or {})
    return VerificationInput("ver_1", base, simulated, runs, NOW - timedelta(days=age))


def outcome(kind: O, *, agent: str = "agent_a", age: float = 0.0, same_version: bool = True) -> OutcomeInput:
    return OutcomeInput(agent, kind, NOW - timedelta(days=age), same_version)


def inputs(**changes: Any) -> TrustInputs:
    base = TrustInputs(
        lesson_id="lesson_x",
        version=1,
        lifecycle_status=S.VERIFIED,
        claims=CLAIMS,
        source_type=SourceType.AGENT_RUN,
        reference_evidence_count=1,
        memory_tier=MemoryTier.SHARED,
        version_created_at=NOW - timedelta(days=1),
        verification=verification(),
    )
    return replace(base, **changes)


def assess(**changes: Any):
    return assess_trust(inputs(**changes), now=NOW)


# ----------------------------------------------------------------- trust levels
def test_live_verified_lesson_with_full_support_is_high_trust() -> None:
    result = assess()
    assert result.components.verification == 1.0
    assert result.components.provenance == pytest.approx(0.8)  # AGENT_RUN 0.7 + reference evidence 0.1
    assert result.components.outcome == 0.5  # neutral prior, no outcomes
    assert result.trust_score == pytest.approx(0.55 + 0.15 * 0.8 + 0.30 * 0.5)
    assert result.freshness == 1.0 and result.freshness_level is FreshnessLevel.FRESH
    assert result.effective_score == result.trust_score
    assert result.trust_level is TrustLevel.HIGH
    assert result.verification_id == "ver_1" and not result.simulated_verification


def test_simulated_verification_is_discounted_and_capped_at_medium() -> None:
    result = assess(verification=verification(simulated=True))
    assert result.components.verification == 0.5
    assert result.simulated_verification
    assert result.trust_level is TrustLevel.MEDIUM
    assert any("simulated (FAKE)" in reason for reason in result.reasons)
    # Even if a policy stopped discounting simulated evidence, the level stays capped at MEDIUM.
    lenient = TrustPolicy(simulated_verification_factor=1.0)
    boosted = assess_trust(
        inputs(
            verification=verification(simulated=True),
            outcomes=[outcome(O.SUCCESS, agent=f"agent_{i}") for i in range(10)],
        ),
        now=NOW,
        policy=lenient,
    )
    assert boosted.effective_score >= lenient.high_threshold
    assert boosted.trust_level is TrustLevel.MEDIUM


def test_conditional_status_caps_trust() -> None:
    result = assess(lifecycle_status=S.CONDITIONAL)
    assert result.trust_score == 0.75
    assert result.components.lifecycle_cap == 0.75
    assert any("caps trust at 0.75" in reason for reason in result.reasons)


@pytest.mark.parametrize("status", [S.QUARANTINED, S.DEPRECATED])
def test_quarantined_and_deprecated_lessons_are_untrusted(status: S) -> None:
    result = assess(lifecycle_status=status, outcomes=[outcome(O.SUCCESS)])
    assert result.trust_score == 0.0
    assert result.trust_level is TrustLevel.UNTRUSTED


def test_contradicted_critical_claim_makes_lesson_untrusted() -> None:
    result = assess(lifecycle_status=S.NEEDS_REVIEW, verification=verification(verdicts={"c1": V.CONTRADICTED}))
    assert result.trust_level is TrustLevel.UNTRUSTED
    assert any("c1 (CRITICAL) was contradicted" in reason for reason in result.reasons)
    assert any("CRITICAL claim was contradicted" in reason for reason in result.reasons)


def test_contradicted_informational_claim_only_lowers_score() -> None:
    result = assess(verification=verification(verdicts={"c4": V.CONTRADICTED}))
    assert result.components.verification == pytest.approx(8 / 9)  # weights 3+3+2 of 9
    assert result.trust_level is not TrustLevel.UNTRUSTED


def test_trust_thresholds_map_to_levels() -> None:
    policy = TrustPolicy()
    from backend.app.memory.trust.model import trust_level

    assert trust_level(0.75, policy) is TrustLevel.HIGH
    assert trust_level(0.7499, policy) is TrustLevel.MEDIUM
    assert trust_level(0.5, policy) is TrustLevel.MEDIUM
    assert trust_level(0.25, policy) is TrustLevel.LOW
    assert trust_level(0.2499, policy) is TrustLevel.UNTRUSTED


# ----------------------------------------------------------------- missing evidence
def test_missing_verification_is_reported_and_caps_level_at_low() -> None:
    result = assess(lifecycle_status=S.CANDIDATE, verification=None)
    assert result.components.verification == 0.0
    assert result.trust_level is TrustLevel.LOW
    assert result.verification_id is None
    assert "No applied verification report for this lesson version." in result.missing_evidence
    assert result.freshness_anchor is FreshnessAnchor.CREATED


def test_insufficient_and_unassessed_claims_earn_partial_or_no_credit() -> None:
    v = verification(verdicts={"c3": V.INSUFFICIENT_EVIDENCE})
    del v.verdicts["c4"]  # type: ignore[attr-defined]  # mutable dict inside frozen dataclass
    result = assess(verification=v)
    # c1, c2 supported (6) + c3 insufficient (2 * 0.25) + c4 unassessed (0) of 9
    assert result.components.verification == pytest.approx(6.5 / 9)
    assert "Claim c3 (IMPORTANT) has insufficient evidence." in result.missing_evidence
    assert "Claim c4 (INFORMATIONAL) was not assessed." in result.missing_evidence


def test_missing_reference_evidence_fixture_runs_and_outcomes_are_listed() -> None:
    result = assess(reference_evidence_count=0, verification=verification(runs=0))
    assert "Lesson cites no reference evidence." in result.missing_evidence
    assert "Verification recorded no completed fixture run." in result.missing_evidence
    assert any(item.startswith("No outcome has been reported") for item in result.missing_evidence)
    assert result.components.provenance == pytest.approx(0.7)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (SourceType.RUNBOOK_REVIEW, 1.0),
        (SourceType.AGENT_RUN, 0.8),
        (SourceType.STRUCTURED_LESSON, 0.7),
        (SourceType.EXTERNAL_EXECUTION_TRACE, 0.6),
        (SourceType.EXTERNAL_CONVERSATION, 0.4),
    ],
)
def test_provenance_prior_by_source_type(source: SourceType, expected: float) -> None:
    assert assess(source_type=source).components.provenance == pytest.approx(expected)


def test_reference_tier_gets_provenance_bonus() -> None:
    shared = assess(reference_evidence_count=0)
    reference = assess(reference_evidence_count=0, memory_tier=MemoryTier.REFERENCE)
    assert reference.components.provenance == pytest.approx(shared.components.provenance + 0.1)


# ----------------------------------------------------------------- freshness decay
@pytest.mark.parametrize(
    ("age", "freshness", "level"),
    [
        (0, 1.0, FreshnessLevel.FRESH),
        (45, 0.5**0.5, FreshnessLevel.FRESH),
        (90, 0.5, FreshnessLevel.AGING),
        (130, 0.5 ** (130 / 90), FreshnessLevel.AGING),
        (180, 0.25, FreshnessLevel.STALE),
        (365, 0.5 ** (365 / 90), FreshnessLevel.STALE),
    ],
)
def test_freshness_halves_every_half_life(age: float, freshness: float, level: FreshnessLevel) -> None:
    result = assess(verification=verification(age=age))
    assert result.freshness == pytest.approx(freshness, abs=1e-6)
    assert result.freshness_level is level
    assert result.evidence_age_days == pytest.approx(age)
    assert result.freshness_anchor is FreshnessAnchor.VERIFICATION


def test_staleness_discounts_effective_score_and_level() -> None:
    fresh = assess()
    stale = assess(verification=verification(age=360))
    assert stale.trust_score == fresh.trust_score  # evidence itself unchanged
    assert stale.effective_score == pytest.approx(fresh.trust_score * (0.6 + 0.4 * 0.5**4))
    assert fresh.trust_level is TrustLevel.HIGH
    assert stale.trust_level is TrustLevel.MEDIUM
    assert any("stale" in reason for reason in stale.reasons)


def test_effective_score_never_drops_below_freshness_floor() -> None:
    ancient = assess(verification=verification(age=10_000))
    assert ancient.freshness == pytest.approx(0.0, abs=1e-6)
    assert ancient.effective_score == pytest.approx(ancient.trust_score * 0.6)


def test_recent_positive_outcome_refreshes_but_failure_does_not() -> None:
    old = verification(age=300)
    refreshed = assess(verification=old, outcomes=[outcome(O.SUCCESS, age=2)])
    assert refreshed.freshness_anchor is FreshnessAnchor.OUTCOME
    assert refreshed.evidence_age_days == pytest.approx(2)
    assert refreshed.freshness_level is FreshnessLevel.FRESH
    failed = assess(verification=old, outcomes=[outcome(O.FAILURE, age=2)])
    assert failed.freshness_anchor is FreshnessAnchor.VERIFICATION
    assert failed.freshness_level is FreshnessLevel.STALE


def test_previous_version_outcomes_do_not_refresh() -> None:
    result = assess(verification=verification(age=300), outcomes=[outcome(O.SUCCESS, age=1, same_version=False)])
    assert result.freshness_anchor is FreshnessAnchor.VERIFICATION


def test_future_evidence_counts_as_brand_new() -> None:
    result = assess(verification=verification(age=-5))
    assert result.evidence_age_days == 0.0 and result.freshness == 1.0


def test_decay_helper() -> None:
    assert decay(0, 90) == 1.0
    assert decay(90, 90) == 0.5
    assert decay(30, 30) == 0.5


# ----------------------------------------------------------------- outcome influence
def test_successful_outcomes_raise_trust_and_failures_lower_it() -> None:
    neutral = assess(verification=verification(simulated=True))
    good = assess(
        verification=verification(simulated=True),
        outcomes=[outcome(O.SUCCESS, agent=f"agent_{i}") for i in range(3)],
    )
    bad = assess(
        verification=verification(simulated=True),
        outcomes=[outcome(O.FAILURE, agent=f"agent_{i}") for i in range(3)],
    )
    assert good.components.outcome == pytest.approx((1 + 3) / (2 + 3))
    assert bad.components.outcome == pytest.approx(1 / (2 + 3))
    assert bad.trust_score < neutral.trust_score < good.trust_score
    assert any("FAILURE outcome(s)" in reason for reason in bad.reasons)
    assert good.outcomes.counts[O.SUCCESS] == 3 and good.outcomes.distinct_agents == 3


def test_outcomes_can_drop_a_verified_lesson_out_of_high_trust() -> None:
    result = assess(outcomes=[outcome(O.FAILURE, agent=f"agent_{i}") for i in range(6)])
    assert result.trust_level is TrustLevel.MEDIUM


def test_partial_outcome_counts_half_and_inconclusive_is_ignored() -> None:
    partial = assess(outcomes=[outcome(O.PARTIAL)])
    assert partial.components.outcome == pytest.approx(0.5)
    assert partial.outcomes.evidence_weight == pytest.approx(1.0)
    inconclusive = assess(outcomes=[outcome(O.INCONCLUSIVE), outcome(O.INCONCLUSIVE, agent="agent_b")])
    assert inconclusive.components.outcome == 0.5
    assert inconclusive.outcomes.evidence_weight == 0.0
    assert inconclusive.outcomes.counts[O.INCONCLUSIVE] == 2
    assert any("all INCONCLUSIVE" in item for item in inconclusive.missing_evidence)


def test_single_agent_influence_is_capped() -> None:
    spam = assess(outcomes=[outcome(O.SUCCESS, agent="agent_a") for _ in range(50)])
    three_agents = assess(outcomes=[outcome(O.SUCCESS, agent=f"agent_{i}") for i in range(3)])
    assert spam.outcomes.evidence_weight == pytest.approx(3.0)
    assert spam.components.outcome == pytest.approx(three_agents.components.outcome)


def test_old_and_previous_version_outcomes_weigh_less() -> None:
    recent = assess(outcomes=[outcome(O.FAILURE)])
    old = assess(outcomes=[outcome(O.FAILURE, age=90)])
    previous = assess(outcomes=[outcome(O.FAILURE, same_version=False)])
    assert old.outcomes.evidence_weight == pytest.approx(0.5)
    assert previous.outcomes.evidence_weight == pytest.approx(0.5)
    assert recent.components.outcome < old.components.outcome
    assert old.components.outcome == pytest.approx(previous.components.outcome)


def test_more_successes_never_reduce_trust() -> None:
    scores = [
        assess(outcomes=[outcome(O.SUCCESS, agent=f"agent_{i}") for i in range(n)]).trust_score for n in range(6)
    ]
    assert scores == sorted(scores)


# ----------------------------------------------------------------- policy
@pytest.mark.parametrize(
    "changes",
    [
        {"verification_weight": 0.9},
        {"half_life_days": 0},
        {"fresh_threshold": 0.2, "aging_threshold": 0.5},
        {"high_threshold": 0.4, "medium_threshold": 0.5},
        {"freshness_floor": 1.5},
    ],
)
def test_invalid_policy_is_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        TrustPolicy(**changes)


def test_custom_policy_changes_half_life_and_version() -> None:
    policy = TrustPolicy(version="trust-policy-test", half_life_days=30)
    result = assess_trust(inputs(verification=verification(age=30)), now=NOW, policy=policy)
    assert result.freshness == pytest.approx(0.5)
    assert result.policy_version == "trust-policy-test"


# ----------------------------------------------------------------- service (SQLite)
class MutableClock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(microseconds=1)
        return self.now

    def advance(self, days: float) -> None:
        self.now += timedelta(days=days)


@pytest.fixture
def mclock() -> MutableClock:
    return MutableClock()


@pytest.fixture
def lessons(memory_db: MemoryDatabase, mclock: MutableClock) -> LessonRepository:
    return LessonRepository(memory_db, clock=mclock)


@pytest.fixture
def lifecycle(memory_db: MemoryDatabase, mclock: MutableClock, lessons: LessonRepository) -> LifecycleService:
    return LifecycleService(memory_db, clock=mclock, lessons=lessons)


@pytest.fixture
def outcomes(memory_db: MemoryDatabase, mclock: MutableClock) -> OutcomeRepository:
    return OutcomeRepository(memory_db, clock=mclock)


@pytest.fixture
def trust(memory_db: MemoryDatabase, mclock: MutableClock, lessons: LessonRepository, outcomes: OutcomeRepository):
    return TrustService(memory_db, clock=mclock, lessons=lessons, outcomes=outcomes)


def report_at(record: LessonRecord, when: datetime, **kwargs: Any):
    report = make_report(record, **kwargs)
    return report.model_copy(update={"created_at": when})


def feedback(record: LessonRecord, kind: O, *, n: int, agent: str = "agent_beta", when: datetime = NOW):
    data = {
        **load_fixture("outcome_feedback"),
        "feedback_id": f"feedback_{n:04d}",
        "agent_id": agent,
        "run_id": f"run_{n:04d}",
        "lesson_id": record.lesson_id,
        "lesson_version": record.version,
        "outcome": kind.value,
        "created_at": when.isoformat(),
    }
    return OutcomeFeedback.model_validate(data)


def test_service_scores_candidate_then_verified_lesson(
    lessons: LessonRepository, lifecycle: LifecycleService, trust: TrustService, lesson_draft: LessonDraft
) -> None:
    record = lessons.publish_candidate(lesson_draft, "idem_1").record
    candidate = trust.assess_lesson(record.lesson_id)
    assert candidate.lifecycle_status is S.CANDIDATE
    assert candidate.trust_level is TrustLevel.LOW
    assert candidate.freshness_anchor is FreshnessAnchor.CREATED
    assert "No applied verification report for this lesson version." in candidate.missing_evidence

    lifecycle.apply_verification_report(report_at(record, NOW, verification_id="ver_fake"))
    simulated = trust.assess_lesson(record.lesson_id)
    assert simulated.verification_id == "ver_fake" and simulated.simulated_verification
    assert simulated.components.verification == 0.5
    assert simulated.components.provenance == pytest.approx(0.8)  # fixture: AGENT_RUN + reference evidence
    assert simulated.trust_level is TrustLevel.MEDIUM
    assert simulated.freshness_anchor is FreshnessAnchor.VERIFICATION


def test_service_live_verification_is_high_and_decays_with_time(
    lessons: LessonRepository,
    lifecycle: LifecycleService,
    trust: TrustService,
    lesson_draft: LessonDraft,
    mclock: MutableClock,
) -> None:
    record = lessons.publish_candidate(lesson_draft, "idem_1").record
    lifecycle.apply_verification_report(report_at(record, NOW, verification_id="ver_live", live=True))
    assert trust.assess_lesson(record.lesson_id).trust_level is TrustLevel.HIGH
    mclock.advance(400)
    aged = trust.assess_lesson(record.lesson_id)
    assert aged.freshness_level is FreshnessLevel.STALE
    assert aged.trust_level is TrustLevel.MEDIUM
    assert aged.evidence_age_days == pytest.approx(400, abs=0.01)


def test_service_outcomes_move_trust(
    lessons: LessonRepository,
    lifecycle: LifecycleService,
    outcomes: OutcomeRepository,
    trust: TrustService,
    lesson_draft: LessonDraft,
) -> None:
    record = lessons.publish_candidate(lesson_draft, "idem_1").record
    verified = lifecycle.apply_verification_report(report_at(record, NOW, live=True))
    before = trust.assess_lesson(record.lesson_id)
    for i in range(4):
        outcomes.record_outcome(feedback(verified, O.FAILURE, n=i, agent=f"agent_{i}"))
    after = trust.assess_lesson(record.lesson_id)
    assert after.outcomes.counts[O.FAILURE] == 4
    assert after.components.outcome < before.components.outcome
    assert after.trust_score < before.trust_score
    assert after.trust_level is TrustLevel.MEDIUM


def test_service_ignores_outcomes_of_later_versions_and_discounts_earlier_ones(
    lessons: LessonRepository,
    lifecycle: LifecycleService,
    outcomes: OutcomeRepository,
    trust: TrustService,
    lesson_draft: LessonDraft,
) -> None:
    v1 = lessons.publish_candidate(lesson_draft, "idem_1").record
    v1 = lifecycle.apply_verification_report(report_at(v1, NOW, live=True))
    v2 = lessons.create_version(
        v1.lesson_id,
        LessonDraft.model_validate({**lesson_draft.model_dump(mode="json"), "title": "Index orders.customer_id v2"}),
        idempotency_key="idem_2",
        expected_current_version=1,
    ).record
    outcomes.record_outcome(feedback(v1, O.SUCCESS, n=1))
    outcomes.record_outcome(feedback(v2, O.FAILURE, n=2))
    current = trust.assess_lesson(v1.lesson_id)
    assert current.version == 2
    assert current.outcomes.counts[O.SUCCESS] == 1 and current.outcomes.counts[O.FAILURE] == 1
    assert current.outcomes.evidence_weight == pytest.approx(1.5)  # v1 outcome at half weight
    old = trust.assess_lesson(v1.lesson_id, 1)
    assert old.outcomes.counts[O.FAILURE] == 0  # v2's failure says nothing about v1
    assert old.outcomes.evidence_weight == pytest.approx(1.0)


def test_service_future_dated_outcome_is_capped_to_receipt_time(
    lessons: LessonRepository,
    lifecycle: LifecycleService,
    outcomes: OutcomeRepository,
    trust: TrustService,
    lesson_draft: LessonDraft,
    mclock: MutableClock,
) -> None:
    record = lessons.publish_candidate(lesson_draft, "idem_1").record
    verified = lifecycle.apply_verification_report(report_at(record, NOW, live=True))
    outcomes.record_outcome(feedback(verified, O.SUCCESS, n=1, when=NOW + timedelta(days=365)))
    mclock.advance(200)
    result = trust.assess_lesson(record.lesson_id)
    assert result.freshness_anchor is FreshnessAnchor.OUTCOME
    assert result.evidence_age_days == pytest.approx(200, abs=0.01)  # not "brand new"
    assert result.freshness_level is FreshnessLevel.STALE


def test_service_quarantine_makes_lesson_untrusted(
    lessons: LessonRepository, lifecycle: LifecycleService, trust: TrustService, lesson_draft: LessonDraft
) -> None:
    record = lessons.publish_candidate(lesson_draft, "idem_1").record
    lifecycle.apply_verification_report(report_at(record, NOW, live=True))
    lifecycle.transition_status(record.lesson_id, 1, S.QUARANTINED, reason="conflicting evidence")
    result = trust.assess_lesson(record.lesson_id)
    assert result.trust_level is TrustLevel.UNTRUSTED and result.trust_score == 0.0


def test_service_contradicted_report_marks_untrusted(
    lessons: LessonRepository, lifecycle: LifecycleService, trust: TrustService, lesson_draft: LessonDraft
) -> None:
    record = lessons.publish_candidate(lesson_draft, "idem_1").record
    lifecycle.apply_verification_report(
        report_at(record, NOW, live=True, verdicts={"claim_001": V.CONTRADICTED})
    )
    result = trust.assess_lesson(record.lesson_id)
    assert result.lifecycle_status is S.NEEDS_REVIEW
    assert result.trust_level is TrustLevel.UNTRUSTED


def test_service_assess_all_is_ordered_and_read_only(
    memory_db: MemoryDatabase,
    lessons: LessonRepository,
    lifecycle: LifecycleService,
    trust: TrustService,
    lesson_draft: LessonDraft,
) -> None:
    first = lessons.publish_candidate(lesson_draft, "idem_1").record
    second = lessons.publish_candidate(
        LessonDraft.model_validate({**lesson_draft.model_dump(mode="json"), "title": "Another lesson"}), "idem_2"
    ).record
    lifecycle.apply_verification_report(report_at(second, NOW, recommendation=LifecycleRecommendation.CONDITIONAL))
    with memory_db.connection() as c:
        events = c.execute("SELECT count(*) FROM audit_events").fetchone()[0]
    results = trust.assess_all()
    assert [r.lesson_id for r in results] == sorted([first.lesson_id, second.lesson_id])
    by_id = {r.lesson_id: r for r in results}
    assert by_id[second.lesson_id].lifecycle_status is S.CONDITIONAL
    with memory_db.connection() as c:
        assert c.execute("SELECT count(*) FROM audit_events").fetchone()[0] == events


def test_service_unknown_lesson_is_not_found(trust: TrustService) -> None:
    with pytest.raises(MemoryNotFoundError):
        trust.assess_lesson("lesson_missing")


def test_service_empty_memory(trust: TrustService) -> None:
    assert trust.assess_all() == []
