"""Independent verification contracts (Member 3 output, consumed by Member 1)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .base import (
    Identifier,
    MediumText,
    ShortText,
    StrictModel,
    Timestamp,
    VersionedModel,
    utc_now,
)
from .enums import (
    ClaimVerdict,
    EvidenceType,
    LifecycleRecommendation,
    ProviderMode,
    ToolExecutionStatus,
)


def _assert_simulation_label(mode: ProviderMode, is_simulated: bool, *, what: str) -> None:
    if mode is ProviderMode.FAKE and not is_simulated:
        raise ValueError(f"{what}: FAKE mode must set is_simulated=True")
    if is_simulated and mode is not ProviderMode.FAKE:
        raise ValueError(f"{what}: is_simulated=True requires verifier_mode=FAKE")


class FixtureRun(StrictModel):
    """Record of one deterministic fixture execution executed by the verifier."""

    fixture_run_id: Identifier
    fixture_id: Identifier
    status: ToolExecutionStatus
    simulated: bool
    started_at: Timestamp
    completed_at: Timestamp
    notes: MediumText

    @model_validator(mode="after")
    def _validate(self) -> "FixtureRun":
        if self.completed_at < self.started_at:
            raise ValueError("completed_at must not be before started_at")
        return self


class EvidenceRecord(StrictModel):
    """One piece of evidence supporting or contradicting a specific lesson claim."""

    evidence_id: Identifier
    lesson_id: Identifier
    lesson_version: int = Field(ge=1)
    claim_id: Identifier | None = None
    evidence_type: EvidenceType
    source: Literal["SANDBOX", "FIXTURE", "RUNBOOK", "TRACE"]
    description: str = Field(min_length=5, max_length=1000)
    observed_value: str | None = Field(default=None, max_length=1000)
    fixture_run_id: Identifier | None = None
    is_simulated: bool
    verifier_mode: ProviderMode
    created_at: Timestamp = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _validate(self) -> "EvidenceRecord":
        _assert_simulation_label(self.verifier_mode, self.is_simulated, what="EvidenceRecord")
        return self


class ClaimAssessment(StrictModel):
    """Verifier verdict for one atomic claim, bound to evidence."""

    assessment_id: Identifier
    claim_id: Identifier
    verdict: ClaimVerdict
    rationale: str = Field(min_length=5, max_length=1500)
    evidence_ids: list[Identifier] = Field(default_factory=list, max_length=12)
    limitations: list[ShortText] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def _validate(self) -> "ClaimAssessment":
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("evidence_ids must be unique")
        if self.verdict in (ClaimVerdict.SUPPORTED, ClaimVerdict.CONTRADICTED) and not self.evidence_ids:
            raise ValueError("SUPPORTED and CONTRADICTED verdicts require at least one evidence_id")
        return self


class VerdictRecommendation(StrictModel):
    """Verifier's lifecycle recommendation. NOT an authoritative lifecycle status."""

    recommended_status: LifecycleRecommendation
    rationale: str = Field(min_length=5, max_length=1500)
    limitations: list[ShortText] = Field(default_factory=list, max_length=10)


class VerificationReport(VersionedModel):
    """Version-bound verification report for one specific lesson version."""

    verification_id: Identifier
    lesson_id: Identifier
    lesson_version: int = Field(ge=1)
    verifier_version: ShortText
    policy_version: ShortText
    fixture_runs: list[FixtureRun] = Field(default_factory=list, max_length=20)
    claim_assessments: list[ClaimAssessment] = Field(min_length=1, max_length=20)
    recommendation: VerdictRecommendation
    limitations: list[ShortText] = Field(default_factory=list, max_length=12)
    verifier_mode: ProviderMode
    is_simulated: bool
    created_at: Timestamp = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _validate(self) -> "VerificationReport":
        _assert_simulation_label(self.verifier_mode, self.is_simulated, what="VerificationReport")
        claim_ids = [item.claim_id for item in self.claim_assessments]
        if len(set(claim_ids)) != len(claim_ids):
            raise ValueError("claim_assessments must contain each claim_id at most once")
        return self


class RunbookReference(StrictModel):
    """Trusted pointer to curated reference material. It never carries executable content."""

    runbook_id: Identifier
    title: str = Field(min_length=3, max_length=160)
    version: ShortText
    issuer: ShortText
    canonical_reference: MediumText
    content_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    description: str = Field(min_length=5, max_length=600)
    source: Literal["CURATED_RUNBOOK_REGISTRY"] = "CURATED_RUNBOOK_REGISTRY"


class RunbookClaimComparison(StrictModel):
    """Comparison of one candidate claim against the curated runbook evidence."""

    claim_id: Identifier
    runbook_claim: str = Field(min_length=5, max_length=600)
    comparison: ClaimVerdict
    rationale: str = Field(min_length=5, max_length=1000)
    reference_section: ShortText
    evidence_ids: list[Identifier] = Field(default_factory=list, max_length=12)


class GammaClaimReview(StrictModel):
    """Gamma's comparison of one candidate claim against runbook material (advisory only)."""

    claim_id: Identifier | None = None
    candidate_claim: str = Field(min_length=5, max_length=600)
    runbook_claim: str = Field(min_length=5, max_length=600)
    comparison: ClaimVerdict
    rationale: str = Field(min_length=5, max_length=1000)
    reference_section: ShortText


class GammaReview(StrictModel):
    """Structured adversarial review produced by Agent Gamma.

    Gamma's review is advisory: it cannot change lifecycle status, action permissions
    or verifier conclusions, and runbook/lesson content never becomes executable.
    """

    summary: str = Field(min_length=10, max_length=1500)
    comparisons: list[GammaClaimReview] = Field(default_factory=list, max_length=12)
    missing_preconditions: list[ShortText] = Field(default_factory=list, max_length=10)
    dangerous_generalizations: list[ShortText] = Field(default_factory=list, max_length=10)
    further_checks: list[ShortText] = Field(default_factory=list, max_length=10)
    uncertainties: list[ShortText] = Field(default_factory=list, max_length=10)


class RunbookVerificationResult(VersionedModel):
    """Runbook-backed verification result returned by VerifierPort.verify_with_runbook."""

    runbook: RunbookReference
    lesson_id: Identifier | None = None
    lesson_version: int | None = Field(default=None, ge=1)
    comparisons: list[RunbookClaimComparison] = Field(default_factory=list, max_length=20)
    report: VerificationReport | None = None
    limitations: list[ShortText] = Field(default_factory=list, max_length=12)
    verifier_mode: ProviderMode
    is_simulated: bool
    generated_at: Timestamp = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _validate(self) -> "RunbookVerificationResult":
        _assert_simulation_label(self.verifier_mode, self.is_simulated, what="RunbookVerificationResult")
        if (self.lesson_id is None) != (self.lesson_version is None):
            raise ValueError("lesson_id and lesson_version must be supplied together")
        if self.report is not None:
            if self.lesson_id is not None and self.report.lesson_id != self.lesson_id:
                raise ValueError("report.lesson_id must match runbook result lesson_id")
            if self.lesson_version is not None and self.report.lesson_version != self.lesson_version:
                raise ValueError("report.lesson_version must match runbook result lesson_version")
        return self
