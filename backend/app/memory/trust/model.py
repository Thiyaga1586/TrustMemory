"""Pure trust and freshness model for stored lessons.

Everything here is deterministic and free of I/O: ``TrustService`` gathers the inputs
from SQLite, and ``assess_trust`` turns them into a ``TrustAssessment``. The model
never invents evidence:

* **Verification** (Member 3's reports, as stored by the lifecycle service) is the main
  signal. Claims are weighted by criticality; contradicted or unassessed claims earn
  nothing, and simulated (FAKE) verification is discounted because it is not
  independent evidence.
* **Provenance** gives a small prior from where the lesson came from.
* **Outcomes** reported by agents move a Beta(1, 1) prior: with no outcomes the score is
  neutral (0.5); recent outcomes weigh more; one agent cannot dominate.
* **Lifecycle** caps the score (a quarantined lesson is never trusted).
* **Freshness** decays exponentially with the age of the newest evidence (verification
  or a positive outcome), and discounts the trust score into ``effective_score``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from backend.app.contracts.enums import (
    ClaimCriticality,
    ClaimVerdict,
    LessonLifecycleStatus,
    OutcomeType,
    SourceType,
)
from backend.app.memory.enums import MemoryTier

S = LessonLifecycleStatus

DEFAULT_TRUST_POLICY_VERSION = "trust-policy-2026.1"


class TrustLevel(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    UNTRUSTED = "UNTRUSTED"


class FreshnessLevel(str, Enum):
    FRESH = "FRESH"
    AGING = "AGING"
    STALE = "STALE"


class FreshnessAnchor(str, Enum):
    """Which evidence the lesson's age is measured from."""

    VERIFICATION = "VERIFICATION"
    OUTCOME = "OUTCOME"
    CREATED = "CREATED"  # no evidence at all: age of the lesson version itself


_LEVEL_ORDER = (TrustLevel.UNTRUSTED, TrustLevel.LOW, TrustLevel.MEDIUM, TrustLevel.HIGH)


def _cap_level(level: TrustLevel, ceiling: TrustLevel) -> TrustLevel:
    return _LEVEL_ORDER[min(_LEVEL_ORDER.index(level), _LEVEL_ORDER.index(ceiling))]


@dataclass(frozen=True)
class TrustPolicy:
    """Tunable parameters. Changing any value should change ``version``."""

    version: str = DEFAULT_TRUST_POLICY_VERSION
    # combination weights (sum to 1)
    verification_weight: float = 0.55
    provenance_weight: float = 0.15
    outcome_weight: float = 0.30
    # verification
    criticality_weights: Mapping[ClaimCriticality, float] = field(
        default_factory=lambda: {
            ClaimCriticality.CRITICAL: 3.0,
            ClaimCriticality.IMPORTANT: 2.0,
            ClaimCriticality.INFORMATIONAL: 1.0,
        }
    )
    insufficient_credit: float = 0.25  # partial credit for INSUFFICIENT_EVIDENCE claims
    simulated_verification_factor: float = 0.5
    # provenance prior
    source_scores: Mapping[SourceType, float] = field(
        default_factory=lambda: {
            SourceType.RUNBOOK_REVIEW: 0.9,
            SourceType.AGENT_RUN: 0.7,
            SourceType.STRUCTURED_LESSON: 0.6,
            SourceType.EXTERNAL_EXECUTION_TRACE: 0.5,
            SourceType.EXTERNAL_CONVERSATION: 0.3,
        }
    )
    reference_evidence_bonus: float = 0.1
    reference_tier_bonus: float = 0.1
    # outcomes
    outcome_values: Mapping[OutcomeType, float | None] = field(
        default_factory=lambda: {
            OutcomeType.IMPROVED: 1.0,
            OutcomeType.SUCCESS: 1.0,
            OutcomeType.PARTIAL: 0.5,
            OutcomeType.FAILURE: 0.0,
            OutcomeType.INCONCLUSIVE: None,  # carries no signal
        }
    )
    outcome_prior_success: float = 1.0
    outcome_prior_failure: float = 1.0
    previous_version_outcome_weight: float = 0.5
    max_weight_per_agent: float = 3.0
    # lifecycle caps on trust_score
    lifecycle_caps: Mapping[LessonLifecycleStatus, float] = field(
        default_factory=lambda: {
            S.VERIFIED: 1.0,
            S.CONDITIONAL: 0.75,
            S.VERIFYING: 0.4,
            S.CANDIDATE: 0.4,
            S.NEEDS_REVIEW: 0.25,
            S.QUARANTINED: 0.0,
            S.DEPRECATED: 0.0,
        }
    )
    # freshness
    half_life_days: float = 90.0
    fresh_threshold: float = 0.7  # ~46 days at the default half-life
    aging_threshold: float = 0.35  # ~136 days
    freshness_floor: float = 0.6  # effective = trust * (floor + (1 - floor) * freshness)
    # levels (applied to effective_score)
    high_threshold: float = 0.75
    medium_threshold: float = 0.5
    low_threshold: float = 0.25

    def __post_init__(self) -> None:
        total = self.verification_weight + self.provenance_weight + self.outcome_weight
        if abs(total - 1.0) > 1e-9:
            raise ValueError("verification, provenance and outcome weights must sum to 1")
        if self.half_life_days <= 0:
            raise ValueError("half_life_days must be positive")
        if not (0 <= self.aging_threshold <= self.fresh_threshold <= 1):
            raise ValueError("freshness thresholds must satisfy 0 <= aging <= fresh <= 1")
        if not (0 <= self.low_threshold <= self.medium_threshold <= self.high_threshold <= 1):
            raise ValueError("trust thresholds must satisfy 0 <= low <= medium <= high <= 1")
        if not (0 <= self.freshness_floor <= 1):
            raise ValueError("freshness_floor must be within 0..1")


# ----------------------------------------------------------------- inputs
@dataclass(frozen=True)
class ClaimInput:
    claim_id: str
    criticality: ClaimCriticality


@dataclass(frozen=True)
class VerificationInput:
    """An APPLIED verification report for the assessed lesson version."""

    verification_id: str
    verdicts: Mapping[str, ClaimVerdict]
    is_simulated: bool
    completed_fixture_runs: int
    created_at: datetime


@dataclass(frozen=True)
class OutcomeInput:
    agent_id: str
    outcome: OutcomeType
    created_at: datetime
    same_version: bool = True


@dataclass(frozen=True)
class TrustInputs:
    lesson_id: str
    version: int
    lifecycle_status: LessonLifecycleStatus
    claims: Sequence[ClaimInput]
    source_type: SourceType
    reference_evidence_count: int
    memory_tier: MemoryTier
    version_created_at: datetime
    verification: VerificationInput | None = None
    outcomes: Sequence[OutcomeInput] = ()


# ----------------------------------------------------------------- outputs
@dataclass(frozen=True)
class TrustComponents:
    verification: float
    provenance: float
    outcome: float
    lifecycle_cap: float


@dataclass(frozen=True)
class OutcomeSummary:
    counts: Mapping[OutcomeType, int]
    evidence_weight: float  # decayed, per-agent-capped weight of informative outcomes
    distinct_agents: int


@dataclass(frozen=True)
class TrustAssessment:
    lesson_id: str
    version: int
    lifecycle_status: LessonLifecycleStatus
    policy_version: str
    assessed_at: datetime
    trust_level: TrustLevel
    trust_score: float  # evidence-based score before freshness
    effective_score: float  # trust_score discounted by freshness; drives trust_level
    freshness: float
    freshness_level: FreshnessLevel
    freshness_anchor: FreshnessAnchor
    evidence_age_days: float
    components: TrustComponents
    outcomes: OutcomeSummary
    verification_id: str | None
    simulated_verification: bool
    missing_evidence: tuple[str, ...]
    reasons: tuple[str, ...]


# ----------------------------------------------------------------- maths
def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


def _round(value: float) -> float:
    return round(_clamp(value), 6)


def age_days(then: datetime, now: datetime) -> float:
    """Age in days; evidence dated in the future counts as brand new."""
    return max(0.0, (now - then).total_seconds() / 86400.0)


def decay(age: float, half_life_days: float) -> float:
    return 0.5 ** (age / half_life_days)


def freshness_level(freshness: float, policy: TrustPolicy) -> FreshnessLevel:
    if freshness >= policy.fresh_threshold:
        return FreshnessLevel.FRESH
    if freshness >= policy.aging_threshold:
        return FreshnessLevel.AGING
    return FreshnessLevel.STALE


def trust_level(score: float, policy: TrustPolicy) -> TrustLevel:
    if score >= policy.high_threshold:
        return TrustLevel.HIGH
    if score >= policy.medium_threshold:
        return TrustLevel.MEDIUM
    if score >= policy.low_threshold:
        return TrustLevel.LOW
    return TrustLevel.UNTRUSTED


def verification_score(
    claims: Sequence[ClaimInput], verification: VerificationInput | None, policy: TrustPolicy
) -> tuple[float, list[str], list[str]]:
    """Criticality-weighted claim support, discounted when simulated.

    Returns ``(score, missing_evidence, reasons)``.
    """
    missing: list[str] = []
    reasons: list[str] = []
    if verification is None:
        missing.append("No applied verification report for this lesson version.")
        return 0.0, missing, reasons
    total = earned = 0.0
    for claim in claims:
        weight = policy.criticality_weights[claim.criticality]
        total += weight
        verdict = verification.verdicts.get(claim.claim_id)
        if verdict is ClaimVerdict.SUPPORTED:
            earned += weight
        elif verdict is ClaimVerdict.INSUFFICIENT_EVIDENCE:
            earned += weight * policy.insufficient_credit
            missing.append(f"Claim {claim.claim_id} ({claim.criticality.value}) has insufficient evidence.")
        elif verdict is ClaimVerdict.CONTRADICTED:
            reasons.append(f"Claim {claim.claim_id} ({claim.criticality.value}) was contradicted by verification.")
        else:
            missing.append(f"Claim {claim.claim_id} ({claim.criticality.value}) was not assessed.")
    score = earned / total if total else 0.0
    if verification.is_simulated:
        score *= policy.simulated_verification_factor
        reasons.append(
            f"Verification {verification.verification_id} is simulated (FAKE); it is not independent evidence."
        )
    if verification.completed_fixture_runs == 0:
        missing.append("Verification recorded no completed fixture run.")
    return score, missing, reasons


def provenance_score(
    source_type: SourceType, reference_evidence_count: int, tier: MemoryTier, policy: TrustPolicy
) -> tuple[float, list[str]]:
    missing: list[str] = []
    score = policy.source_scores[source_type]
    if reference_evidence_count > 0:
        score += policy.reference_evidence_bonus
    else:
        missing.append("Lesson cites no reference evidence.")
    if tier is MemoryTier.REFERENCE:
        score += policy.reference_tier_bonus
    return _clamp(score), missing


def outcome_score(
    outcomes: Sequence[OutcomeInput], now: datetime, policy: TrustPolicy
) -> tuple[float, OutcomeSummary, list[str], list[str]]:
    """Beta-prior success rate over decayed, per-agent-capped outcome evidence."""
    counts = {item: 0 for item in OutcomeType}
    per_agent: dict[str, list[tuple[float, float]]] = {}
    for item in outcomes:
        counts[item.outcome] += 1
        value = policy.outcome_values[item.outcome]
        if value is None:
            continue
        weight = decay(age_days(item.created_at, now), policy.half_life_days)
        if not item.same_version:
            weight *= policy.previous_version_outcome_weight
        per_agent.setdefault(item.agent_id, []).append((weight, value))

    success = policy.outcome_prior_success
    failure = policy.outcome_prior_failure
    evidence = 0.0
    for entries in per_agent.values():
        agent_weight = sum(weight for weight, _ in entries)
        scale = min(1.0, policy.max_weight_per_agent / agent_weight) if agent_weight else 0.0
        for weight, value in entries:
            success += weight * scale * value
            failure += weight * scale * (1.0 - value)
            evidence += weight * scale
    score = success / (success + failure)
    summary = OutcomeSummary(counts=counts, evidence_weight=round(evidence, 6), distinct_agents=len(per_agent))

    missing: list[str] = []
    reasons: list[str] = []
    if not outcomes:
        missing.append("No outcome has been reported for this lesson; outcome evidence is neutral.")
    elif evidence == 0.0:
        missing.append("Reported outcomes were all INCONCLUSIVE; outcome evidence is neutral.")
    if counts[OutcomeType.FAILURE] and counts[OutcomeType.FAILURE] >= (
        counts[OutcomeType.SUCCESS] + counts[OutcomeType.IMPROVED]
    ):
        reasons.append(f"{counts[OutcomeType.FAILURE]} reported FAILURE outcome(s) are not outweighed by successes.")
    return score, summary, missing, reasons


def _freshness_anchor(inputs: TrustInputs) -> tuple[FreshnessAnchor, datetime]:
    candidates: list[tuple[datetime, FreshnessAnchor]] = []
    if inputs.verification is not None:
        candidates.append((inputs.verification.created_at, FreshnessAnchor.VERIFICATION))
    candidates.extend(
        (item.created_at, FreshnessAnchor.OUTCOME)
        for item in inputs.outcomes
        if item.same_version and item.outcome in (OutcomeType.SUCCESS, OutcomeType.IMPROVED, OutcomeType.PARTIAL)
    )
    if not candidates:
        return FreshnessAnchor.CREATED, inputs.version_created_at
    when, anchor = max(candidates, key=lambda pair: pair[0])
    return anchor, when


def assess_trust(inputs: TrustInputs, *, now: datetime, policy: TrustPolicy | None = None) -> TrustAssessment:
    policy = policy or TrustPolicy()
    v_score, missing, reasons = verification_score(inputs.claims, inputs.verification, policy)
    p_score, p_missing = provenance_score(
        inputs.source_type, inputs.reference_evidence_count, inputs.memory_tier, policy
    )
    o_score, summary, o_missing, o_reasons = outcome_score(inputs.outcomes, now, policy)
    missing += p_missing + o_missing
    reasons += o_reasons

    cap = policy.lifecycle_caps[inputs.lifecycle_status]
    raw = (
        policy.verification_weight * v_score
        + policy.provenance_weight * p_score
        + policy.outcome_weight * o_score
    )
    trust = min(cap, raw)
    if raw > cap:
        reasons.append(f"Lifecycle {inputs.lifecycle_status.value} caps trust at {cap:.2f}.")

    anchor, anchor_time = _freshness_anchor(inputs)
    age = age_days(anchor_time, now)
    fresh = decay(age, policy.half_life_days)
    f_level = freshness_level(fresh, policy)
    if f_level is FreshnessLevel.STALE:
        reasons.append(f"Newest evidence ({anchor.value.lower()}) is {age:.0f} days old; the lesson is stale.")
    effective = trust * (policy.freshness_floor + (1.0 - policy.freshness_floor) * fresh)

    level = trust_level(effective, policy)
    critical_contradicted = inputs.verification is not None and any(
        claim.criticality is ClaimCriticality.CRITICAL
        and inputs.verification.verdicts.get(claim.claim_id) is ClaimVerdict.CONTRADICTED
        for claim in inputs.claims
    )
    if inputs.lifecycle_status in (S.QUARANTINED, S.DEPRECATED) or critical_contradicted:
        level = TrustLevel.UNTRUSTED
    elif inputs.verification is None:
        level = _cap_level(level, TrustLevel.LOW)
    elif inputs.verification.is_simulated:
        level = _cap_level(level, TrustLevel.MEDIUM)
    if critical_contradicted:
        reasons.append("A CRITICAL claim was contradicted; the lesson is untrusted.")

    return TrustAssessment(
        lesson_id=inputs.lesson_id,
        version=inputs.version,
        lifecycle_status=inputs.lifecycle_status,
        policy_version=policy.version,
        assessed_at=now,
        trust_level=level,
        trust_score=_round(trust),
        effective_score=_round(effective),
        freshness=_round(fresh),
        freshness_level=f_level,
        freshness_anchor=anchor,
        evidence_age_days=round(age, 3),
        components=TrustComponents(
            verification=_round(v_score),
            provenance=_round(p_score),
            outcome=_round(o_score),
            lifecycle_cap=cap,
        ),
        outcomes=summary,
        verification_id=inputs.verification.verification_id if inputs.verification else None,
        simulated_verification=bool(inputs.verification and inputs.verification.is_simulated),
        missing_evidence=tuple(missing),
        reasons=tuple(reasons),
    )


__all__ = [
    "DEFAULT_TRUST_POLICY_VERSION",
    "ClaimInput",
    "FreshnessAnchor",
    "FreshnessLevel",
    "OutcomeInput",
    "OutcomeSummary",
    "TrustAssessment",
    "TrustComponents",
    "TrustInputs",
    "TrustLevel",
    "TrustPolicy",
    "VerificationInput",
    "age_days",
    "assess_trust",
    "decay",
    "freshness_level",
    "outcome_score",
    "provenance_score",
    "trust_level",
    "verification_score",
]
