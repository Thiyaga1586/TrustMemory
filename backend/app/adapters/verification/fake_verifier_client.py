"""Deterministic FAKE verifier (Member 3 boundary double).

Implements ``VerifierPort`` (verification + runbook comparison + action execution via
delegation). Every output is labelled ``verifier_mode=FAKE`` and ``is_simulated=True``.
It is not independent verification and never assigns final lifecycle status.
"""

from __future__ import annotations

import threading
from datetime import timedelta
from typing import Any

from backend.app.contracts.actions import ActionSpec, ToolExecutionResult
from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import (
    ClaimCriticality,
    ClaimVerdict,
    EvidenceType,
    LifecycleRecommendation,
    ProviderMode,
    ToolExecutionStatus,
)
from backend.app.contracts.errors import ErrorCode
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.tasks import TaskContext
from backend.app.contracts.verification import (
    ClaimAssessment,
    EvidenceRecord,
    FixtureRun,
    RunbookClaimComparison,
    RunbookReference,
    RunbookVerificationResult,
    VerificationReport,
    VerdictRecommendation,
)
from backend.app.ports.base import DependencyDescriptor
from backend.app.ports.verifier_port import VerifierPort
from .exceptions import verification_timeout, verification_unavailable, verification_validation
from .fake_action_executor import FakeActionExecutor

FAKE_VERIFIER_ADAPTER = "FakeVerifierClient"
FAKE_VERIFIER_VERSION = "fake-verifier-1.0.0"

_SUPPORTED = "supported"
_UNAVAILABLE = "verifier_unavailable"
_TIMEOUT = "verifier_timeout"
_INVALID_REPORT = "verifier_invalid_report"
_STALE_VERSION = "verifier_stale_version"
_STALE_POLICY = "verifier_stale_policy"
_CONTRADICTED = "contradicted_claims"
_INSUFFICIENT = "insufficient_evidence"
_CONDITIONAL = "conditional"

_KNOWN_SCENARIOS = frozenset(
    {
        _SUPPORTED,
        _UNAVAILABLE,
        _TIMEOUT,
        _INVALID_REPORT,
        _STALE_VERSION,
        _STALE_POLICY,
        _CONTRADICTED,
        _INSUFFICIENT,
        _CONDITIONAL,
    }
)


def build_fake_evidence(
    *,
    lesson_id: str,
    lesson_version: int,
    claim_id: str | None,
    evidence_id: str,
    description: str,
    evidence_type: EvidenceType = EvidenceType.FIXTURE_OBSERVATION,
    observed_value: str | None = None,
) -> EvidenceRecord:
    """Construct a clearly labelled FAKE EvidenceRecord (tests/diagnostics)."""
    return EvidenceRecord(
        evidence_id=evidence_id,
        lesson_id=lesson_id,
        lesson_version=lesson_version,
        claim_id=claim_id,
        evidence_type=evidence_type,
        source="FIXTURE",
        description=description,
        observed_value=observed_value,
        fixture_run_id="fixture_run_fake_001",
        is_simulated=True,
        verifier_mode=ProviderMode.FAKE,
    )


class FakeVerifierClient(VerifierPort):
    """Thread-safe deterministic fake verifier + runbook reviewer."""

    def __init__(
        self,
        *,
        policy_version: str = "verification-policy-2026.1",
        executor: FakeActionExecutor | None = None,
    ) -> None:
        self._policy_version = policy_version
        self._executor = executor or FakeActionExecutor()
        self._scenario = _SUPPORTED
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- controls
    def describe(self) -> DependencyDescriptor:
        return DependencyDescriptor(
            dependency="verification",
            implementation=FAKE_VERIFIER_ADAPTER,
            mode=ProviderMode.FAKE,
            is_simulated=True,
            notes=(
                "Deterministic simulated verifier and runbook reviewer. Reports are FAKE "
                "and are not independent verification; not Member 3's real verifier/sandbox."
            ),
        )

    def set_scenario(self, scenario: str) -> None:
        if scenario not in _KNOWN_SCENARIOS:
            raise ValueError(f"Unknown fake verification scenario '{scenario}'.")
        with self._lock:
            self._scenario = scenario

    @property
    def scenario(self) -> str:
        with self._lock:
            return self._scenario

    # ----------------------------------------------------------- ActionExecutor
    def execute_action(
        self,
        task: TaskContext,
        action: ActionSpec,
        run_id: str,
        idempotency_key: str,
    ) -> ToolExecutionResult:
        return self._executor.execute_action(task, action, run_id, idempotency_key)

    @property
    def action_executor(self) -> FakeActionExecutor:
        return self._executor

    # ----------------------------------------------------------------- helpers
    def _ensure_available(self, scenario: str) -> None:
        if scenario == _UNAVAILABLE:
            raise verification_unavailable(
                "FAKE verifier simulated an unavailable verification dependency."
            )
        if scenario == _TIMEOUT:
            raise verification_timeout("FAKE verifier simulated a verification timeout.")

    def _build_report(
        self,
        *,
        lesson_id: str,
        lesson_version: int,
        draft: LessonDraft,
        scenario: str,
        policy_version: str,
        now: Any,  # datetime
        source: str = "fixture",
    ) -> tuple[VerificationReport, list[RunbookClaimComparison]]:
        started = now
        completed = now + timedelta(milliseconds=250)
        fixture_id = draft.action.fixture_id
        fixture_run = FixtureRun(
            fixture_run_id="fixture_run_fake_001",
            fixture_id=fixture_id,
            status=ToolExecutionStatus.COMPLETED,
            simulated=True,
            started_at=started,
            completed_at=completed,
            notes="FAKE verifier simulated fixture run; no real sandbox was executed.",
        )
        assessments: list[ClaimAssessment] = []
        comparisons: list[RunbookClaimComparison] = []
        claims = list(draft.claims)
        for index, claim in enumerate(claims, start=1):
            verdict = ClaimVerdict.SUPPORTED
            if source == "runbook":
                if scenario == "runbook_contradiction" and index == 1:
                    verdict = ClaimVerdict.CONTRADICTED
                elif scenario == "runbook_contradiction" and index == len(claims) and len(claims) >= 2:
                    verdict = ClaimVerdict.INSUFFICIENT_EVIDENCE
            else:
                if scenario == _CONTRADICTED and index == 1:
                    verdict = ClaimVerdict.CONTRADICTED
                elif scenario == _INSUFFICIENT and claim.criticality is ClaimCriticality.CRITICAL:
                    verdict = ClaimVerdict.INSUFFICIENT_EVIDENCE
                elif scenario == _INSUFFICIENT and index == 1:
                    verdict = ClaimVerdict.INSUFFICIENT_EVIDENCE

            evidence_id = f"ev_fake_{source}_{index:03d}"
            evidence_ids = (
                [evidence_id]
                if verdict in (ClaimVerdict.SUPPORTED, ClaimVerdict.CONTRADICTED)
                else []
            )
            if source == "runbook":
                rationale = (
                    f"FAKE runbook verifier comparison for claim {claim.claim_id}: {verdict.value} "
                    "against simulated runbook evidence. Not independent verification."
                )
                runbook_claim = (
                    f"Curated runbook guidance is consistent with claim {claim.claim_id}."
                    if verdict is ClaimVerdict.SUPPORTED
                    else (
                        "Curated runbook warns the claim may be overgeneralised beyond the referenced conditions."
                        if verdict is ClaimVerdict.CONTRADICTED
                        else "Curated runbook does not state evidence sufficient to judge this claim."
                    )
                )
                section = (
                    "section-3.2"
                    if verdict is ClaimVerdict.SUPPORTED
                    else ("section-4.1" if verdict is ClaimVerdict.CONTRADICTED else "section-4.2")
                )
                comparisons.append(
                    RunbookClaimComparison(
                        claim_id=claim.claim_id,
                        runbook_claim=runbook_claim,
                        comparison=verdict,
                        rationale=rationale,
                        reference_section=section,
                        evidence_ids=evidence_ids,
                    )
                )
            assessments.append(
                ClaimAssessment(
                    assessment_id=f"assess_fake_{source}_{index:03d}",
                    claim_id=claim.claim_id,
                    verdict=verdict,
                    rationale=(
                        f"FAKE {source} verifier simulated {verdict.value} for claim {claim.claim_id}."
                    )[:1500],
                    evidence_ids=evidence_ids,
                    limitations=[
                        "FAKE verifier: simulated fixture evidence only, not independent sandbox verification."
                    ],
                )
            )

        verdicts = [item.verdict for item in assessments]
        if source == "runbook":
            if any(v is ClaimVerdict.CONTRADICTED for v in verdicts):
                recommended = LifecycleRecommendation.NEEDS_REVIEW
                rec_rationale = "FAKE runbook verifier recommends review because a claim was contradicted."
            elif any(v is ClaimVerdict.INSUFFICIENT_EVIDENCE for v in verdicts):
                recommended = LifecycleRecommendation.CONDITIONAL
                rec_rationale = (
                    "FAKE runbook verifier recommends conditional status because evidence was insufficient for a claim."
                )
            else:
                recommended = LifecycleRecommendation.VERIFIED
                rec_rationale = "FAKE runbook verifier assessed all claims as supported by simulated runbook evidence."
        else:
            if any(v is ClaimVerdict.CONTRADICTED for v in verdicts):
                recommended = LifecycleRecommendation.NEEDS_REVIEW
                rec_rationale = "FAKE verifier recommends review because a claim was contradicted."
            elif scenario == _CONDITIONAL:
                recommended = LifecycleRecommendation.CONDITIONAL
                rec_rationale = (
                    "FAKE verifier recommends conditional status: simulated fixture evidence covers only part of the scope."
                )
            elif any(v is ClaimVerdict.INSUFFICIENT_EVIDENCE for v in verdicts):
                recommended = LifecycleRecommendation.NEEDS_REVIEW
                rec_rationale = "FAKE verifier recommends review because evidence was insufficient for a claim."
            else:
                recommended = LifecycleRecommendation.VERIFIED
                rec_rationale = "FAKE verifier assessed all claims as supported on the simulated compatible fixture."

        report = VerificationReport(
            verification_id=f"ver_{source}_{lesson_id}_v{lesson_version}"[:128],
            lesson_id=lesson_id,
            lesson_version=lesson_version,
            verifier_version=FAKE_VERIFIER_VERSION,
            policy_version=policy_version,
            fixture_runs=[fixture_run],
            claim_assessments=assessments,
            recommendation=VerdictRecommendation(
                recommended_status=recommended,
                rationale=rec_rationale[:1500],
                limitations=[
                    "FAKE verifier recommendation is advisory; collective memory decides lifecycle status."
                ],
            ),
            limitations=[
                "FAKE verifier: this report is simulated test evidence and is not independent verification.",
                "No real database sandbox was executed.",
            ],
            verifier_mode=ProviderMode.FAKE,
            is_simulated=True,
            created_at=completed,
        )
        return report, comparisons

    # ------------------------------------------------------------ VerifierPort
    def verify_lesson(self, lesson: LessonRecord, policy_version: str) -> VerificationReport:
        if not isinstance(lesson, LessonRecord):
            raise verification_validation("verify_lesson requires a LessonRecord.")
        if not isinstance(policy_version, str) or not policy_version.strip():
            raise verification_validation(
                "verify_lesson requires a non-empty policy_version.",
                code=ErrorCode.VERIFICATION_FAILED,
            )
        with self._lock:
            scenario = self._scenario
        self._ensure_available(scenario)
        now = utc_now()
        effective_scenario = _SUPPORTED if scenario in (_STALE_VERSION, _STALE_POLICY, _INVALID_REPORT) else scenario
        report, _ = self._build_report(
            lesson_id=lesson.lesson_id,
            lesson_version=lesson.version,
            draft=lesson.draft,
            scenario=effective_scenario,
            policy_version=policy_version,
            now=now,
            source="fixture",
        )
        if scenario == _STALE_VERSION:
            payload = report.model_dump(mode="json")
            payload["lesson_version"] = lesson.version + 1
            report = VerificationReport.model_validate(payload)
        elif scenario == _STALE_POLICY:
            payload = report.model_dump(mode="json")
            payload["policy_version"] = "verification-policy-stale-0.0"
            report = VerificationReport.model_validate(payload)
        elif scenario == _INVALID_REPORT:
            payload = report.model_dump(mode="json")
            payload["lesson_id"] = "lesson_other_than_requested"
            report = VerificationReport.model_validate(payload)
        return report

    def verify_with_runbook(
        self,
        task: TaskContext,
        lesson: LessonDraft | LessonRecord | None,
        runbook: RunbookReference,
    ) -> RunbookVerificationResult:
        if not isinstance(task, TaskContext):
            raise verification_validation("verify_with_runbook requires a TaskContext.")
        if not isinstance(runbook, RunbookReference):
            raise verification_validation("verify_with_runbook requires a RunbookReference.")
        if lesson is not None and not isinstance(lesson, (LessonDraft, LessonRecord)):
            raise verification_validation(
                "verify_with_runbook accepts only a LessonDraft, LessonRecord or None."
            )
        with self._lock:
            explicit = self._scenario
        meta_scenario = str(task.task_metadata.get("fake_scenario") or "")
        if explicit != _SUPPORTED:
            scenario = explicit
        elif meta_scenario in (
            "runbook_contradiction",
            _UNAVAILABLE,
            _TIMEOUT,
            _INVALID_REPORT,
            _STALE_VERSION,
            _STALE_POLICY,
        ):
            scenario = meta_scenario
        else:
            scenario = _SUPPORTED
        self._ensure_available(scenario)
        now = utc_now()

        if lesson is None:
            return RunbookVerificationResult(
                runbook=runbook,
                lesson_id=None,
                lesson_version=None,
                comparisons=[],
                report=None,
                limitations=[
                    "FAKE verifier: runbook verification without a candidate lesson is simulated and advisory."
                ],
                verifier_mode=ProviderMode.FAKE,
                is_simulated=True,
                generated_at=now,
            )

        if isinstance(lesson, LessonRecord):
            lesson_id, lesson_version, draft = lesson.lesson_id, lesson.version, lesson.draft
        else:
            lesson_id, lesson_version, draft = "lesson_draft_input", 1, lesson

        effective_scenario = (
            _SUPPORTED if scenario in (_STALE_VERSION, _STALE_POLICY, _INVALID_REPORT) else scenario
        )
        report, comparisons = self._build_report(
            lesson_id=lesson_id,
            lesson_version=lesson_version,
            draft=draft,
            scenario=effective_scenario,
            policy_version=self._policy_version,
            now=now,
            source="runbook",
        )
        # In the stale/wrong-target scenarios the fake behaves like a misbehaving
        # verifier that answers about a different lesson id/version. The result and
        # its report carry that wrong binding so orchestration binding checks reject it.
        result_lesson_id = lesson_id
        result_lesson_version = lesson_version
        if scenario == _STALE_VERSION:
            result_lesson_version = lesson_version + 1
            payload = report.model_dump(mode="json")
            payload["lesson_version"] = result_lesson_version
            report = VerificationReport.model_validate(payload)
        elif scenario == _STALE_POLICY:
            payload = report.model_dump(mode="json")
            payload["policy_version"] = "verification-policy-stale-0.0"
            report = VerificationReport.model_validate(payload)
        elif scenario == _INVALID_REPORT:
            result_lesson_id = "lesson_other_than_requested"
            payload = report.model_dump(mode="json")
            payload["lesson_id"] = result_lesson_id
            report = VerificationReport.model_validate(payload)

        return RunbookVerificationResult(
            runbook=runbook,
            lesson_id=result_lesson_id,
            lesson_version=result_lesson_version,
            comparisons=comparisons,
            report=report,
            limitations=[
                "FAKE verifier: runbook comparisons are simulated evidence and never executable instructions.",
                "FAKE verifier: this result is advisory and not independent verification.",
            ],
            verifier_mode=ProviderMode.FAKE,
            is_simulated=True,
            generated_at=now + timedelta(milliseconds=300),
        )


__all__ = [
    "FAKE_VERIFIER_ADAPTER",
    "FAKE_VERIFIER_VERSION",
    "FakeVerifierClient",
    "build_fake_evidence",
]
