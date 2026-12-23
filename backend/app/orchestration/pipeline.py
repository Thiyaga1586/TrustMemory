"""Shared candidate-publication and verification pipeline used by Modes 1, 2 and 3."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.app.contracts.enums import (
    FINAL_LIFECYCLE_STATUSES,
    LessonLifecycleStatus,
    ModeResultStatus,
)
from backend.app.contracts.errors import ErrorCode
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.tasks import TaskContext
from backend.app.contracts.verification import (
    RunbookClaimComparison,
    RunbookReference,
    VerificationReport,
)
from backend.app.core.config import Settings
from backend.app.core.errors import (
    CandidatePublicationFailedError,
    MemoryDependencyUnavailableError,
    TrustMemoryError,
    VerificationDependencyUnavailableError,
    VerificationFailedError,
)
from backend.app.ports.base import (
    PortConflictError,
    PortError,
    PortTimeoutError,
    PortUnavailableError,
)
from backend.app.ports.memory_port import MemoryPort
from backend.app.ports.verifier_port import VerifierPort
from . import policies
from .state_machine import OrchestrationState, OrchestrationStateMachine


@dataclass
class VerificationOutcome:
    candidate: LessonRecord
    report: VerificationReport
    lifecycle_status: LessonLifecycleStatus
    status: ModeResultStatus
    runbook_comparisons: list[RunbookClaimComparison] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


class PipelineAbort(Exception):
    """Typed failure carrying the ModeResult status and partial artefacts."""

    def __init__(
        self,
        *,
        status: ModeResultStatus,
        error: TrustMemoryError,
        candidate: LessonRecord | None = None,
        report: VerificationReport | None = None,
        runbook_comparisons: list[RunbookClaimComparison] | None = None,
        limitations: list[str] | None = None,
        verification_requested: bool = False,
    ) -> None:
        super().__init__(error.message)
        self.status = status
        self.error = error
        self.candidate = candidate
        self.report = report
        self.runbook_comparisons = list(runbook_comparisons or [])
        self.limitations = list(limitations or [])
        self.verification_requested = verification_requested


class SharedVerificationPipeline:
    """Owns the single publication -> verification -> lifecycle-application path."""

    def __init__(self, *, memory: MemoryPort, verifier: VerifierPort, settings: Settings) -> None:
        self.memory = memory
        self.verifier = verifier
        self.settings = settings

    # -------------------------------------------------------------- publication
    def publish_candidate(
        self,
        state: OrchestrationStateMachine,
        draft: LessonDraft,
        idempotency_key: str,
    ) -> LessonRecord:
        try:
            record = self.memory.publish_candidate(draft, idempotency_key)
        except PortUnavailableError as exc:
            state.transition(OrchestrationState.DEPENDENCY_UNAVAILABLE, reason="memory_unavailable")
            raise PipelineAbort(
                status=ModeResultStatus.DEPENDENCY_UNAVAILABLE,
                error=MemoryDependencyUnavailableError(
                    f"Memory dependency unavailable while publishing candidate: {exc.message}"[:1000],
                    retryable=True,
                ),
            ) from None
        except PortError as exc:
            state.transition(OrchestrationState.FAILED, reason="candidate_publication_failed")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=CandidatePublicationFailedError(
                    f"Candidate publication failed: {exc.message}"[:1000],
                    code=ErrorCode.CANDIDATE_PUBLICATION_FAILED,
                ),
            ) from None
        except Exception as exc:  # defensive: adapter bug must not leak stack traces
            state.transition(OrchestrationState.FAILED, reason="candidate_publication_failed")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=CandidatePublicationFailedError(
                    f"Candidate publication failed unexpectedly ({type(exc).__name__})."
                ),
            ) from None

        if not isinstance(record, LessonRecord):
            state.transition(OrchestrationState.FAILED, reason="candidate_publication_invalid")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=CandidatePublicationFailedError(
                    "Memory returned an invalid candidate record (expected LessonRecord)."
                ),
            )
        if record.lifecycle_status is not LessonLifecycleStatus.CANDIDATE:
            state.transition(OrchestrationState.FAILED, reason="publish_returned_final_status")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=CandidatePublicationFailedError(
                    "publish_candidate returned a non-CANDIDATE lifecycle status; only memory may assign final status through verification."
                ),
                candidate=record,
            )
        state.transition(OrchestrationState.CANDIDATE_PUBLISHED, reason="candidate admitted as CANDIDATE")
        return record

    # ------------------------------------------------------------- verification
    def verify_and_apply(
        self,
        state: OrchestrationStateMachine,
        task: TaskContext,
        candidate: LessonRecord,
        *,
        use_runbook: bool = False,
        runbook: RunbookReference | None = None,
    ) -> VerificationOutcome:
        failure_code = (
            ErrorCode.RUNBOOK_VERIFICATION_FAILED if use_runbook else ErrorCode.VERIFICATION_FAILED
        )
        state.transition(OrchestrationState.VERIFICATION_REQUESTED, reason="verification_requested")

        report: VerificationReport | None = None
        comparisons: list[RunbookClaimComparison] = []
        extra_limitations: list[str] = []
        try:
            if use_runbook:
                if runbook is None:
                    raise VerificationFailedError(
                        "Runbook verification requires a RunbookReference.",
                        code=failure_code,
                    )
                rb = self.verifier.verify_with_runbook(task, candidate, runbook)
                extra_limitations = list(rb.limitations)
                comparisons = list(rb.comparisons)
                if rb.lesson_id != candidate.lesson_id or rb.lesson_version != candidate.version:
                    raise VerificationFailedError(
                        "Runbook verification result is not bound to the candidate lesson version.",
                        code=failure_code,
                    )
                if rb.report is None:
                    raise VerificationFailedError(
                        "Runbook verification did not include a VerificationReport for the candidate lesson.",
                        code=failure_code,
                    )
                report = rb.report
            else:
                report = self.verifier.verify_lesson(candidate, self.settings.verification_policy_version)
        except (PortUnavailableError, PortTimeoutError) as exc:
            state.transition(
                OrchestrationState.DEPENDENCY_UNAVAILABLE, reason="verification_unavailable"
            )
            raise PipelineAbort(
                status=ModeResultStatus.DEPENDENCY_UNAVAILABLE,
                error=VerificationDependencyUnavailableError(
                    f"Verification dependency unavailable: {exc.message}"[:1000],
                    retryable=True,
                ),
                candidate=candidate,
                verification_requested=True,
                limitations=["Verification did not complete; the candidate remains CANDIDATE."],
            ) from None
        except VerificationFailedError as exc:
            state.transition(OrchestrationState.FAILED, reason="verification_failed")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=exc,
                candidate=candidate,
                verification_requested=True,
                limitations=[exc.message[:500]],
            ) from None
        except PortError as exc:
            state.transition(OrchestrationState.FAILED, reason="verification_failed")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=VerificationFailedError(
                    f"Verification failed: {exc.message}"[:1000],
                    code=failure_code,
                    retryable=exc.retryable,
                ),
                candidate=candidate,
                verification_requested=True,
                limitations=["Verification did not complete; the candidate remains CANDIDATE."],
            ) from None
        except Exception as exc:  # defensive
            state.transition(OrchestrationState.FAILED, reason="verification_failed")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=VerificationFailedError(
                    f"Verification failed unexpectedly ({type(exc).__name__}).",
                    code=failure_code,
                ),
                candidate=candidate,
                verification_requested=True,
            ) from None

        if not isinstance(report, VerificationReport):
            state.transition(OrchestrationState.FAILED, reason="verification_invalid_result")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=VerificationFailedError(
                    "Verifier did not return a VerificationReport.", code=failure_code
                ),
                candidate=candidate,
                verification_requested=True,
            )

        state.transition(OrchestrationState.VERIFICATION_RECEIVED, reason="verification_received")

        # Validate version binding, policy version and complete claim coverage.
        try:
            policies.validate_verification_report(
                report,
                candidate,
                expected_policy_version=self.settings.verification_policy_version,
                runbook_error_code=use_runbook,
            )
        except VerificationFailedError as exc:
            state.transition(OrchestrationState.FAILED, reason="invalid_verification_report")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=exc,
                candidate=candidate,
                verification_requested=True,
                limitations=["Verification report was rejected by version/policy/claim binding checks."],
            ) from None

        # Production fail-closed on simulated verification.
        try:
            policies.enforce_report_mode(report, self.settings)
        except VerificationDependencyUnavailableError as exc:
            state.transition(
                OrchestrationState.DEPENDENCY_UNAVAILABLE,
                reason="simulated_verification_refused",
            )
            raise PipelineAbort(
                status=ModeResultStatus.DEPENDENCY_UNAVAILABLE,
                error=exc,
                candidate=candidate,
                verification_requested=True,
                limitations=[
                    "Simulated verification report refused in production (fail closed); candidate remains CANDIDATE."
                ],
            ) from None

        # Only collective memory may apply the lifecycle change.
        try:
            updated = self.memory.apply_verification_report(report)
        except PortUnavailableError as exc:
            state.transition(
                OrchestrationState.DEPENDENCY_UNAVAILABLE,
                reason="memory_unavailable_applying_report",
            )
            raise PipelineAbort(
                status=ModeResultStatus.DEPENDENCY_UNAVAILABLE,
                error=MemoryDependencyUnavailableError(
                    f"Memory dependency unavailable while applying verification report: {exc.message}"[:1000],
                    retryable=True,
                ),
                candidate=candidate,
                report=report,
                runbook_comparisons=comparisons,
                verification_requested=True,
                limitations=["Verification report was not applied; the candidate may remain CANDIDATE."],
            ) from None
        except PortConflictError as exc:
            state.transition(OrchestrationState.FAILED, reason="verification_report_conflict")
            error_code = exc.code if isinstance(exc.code, ErrorCode) else failure_code
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=VerificationFailedError(
                    f"Memory rejected the verification report: {exc.message}"[:1000],
                    code=error_code,
                ),
                candidate=candidate,
                report=report,
                runbook_comparisons=comparisons,
                verification_requested=True,
                limitations=["Verification report was rejected by memory and was not applied."],
            ) from None
        except PortError as exc:
            state.transition(OrchestrationState.FAILED, reason="verification_apply_failed")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=VerificationFailedError(
                    f"Applying the verification report failed: {exc.message}"[:1000],
                    code=failure_code,
                    retryable=exc.retryable,
                ),
                candidate=candidate,
                report=report,
                runbook_comparisons=comparisons,
                verification_requested=True,
            ) from None
        except Exception as exc:  # defensive
            state.transition(OrchestrationState.FAILED, reason="verification_apply_failed")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=VerificationFailedError(
                    f"Applying the verification report failed unexpectedly ({type(exc).__name__}).",
                    code=failure_code,
                ),
                candidate=candidate,
                report=report,
                runbook_comparisons=comparisons,
                verification_requested=True,
            ) from None

        if (
            not isinstance(updated, LessonRecord)
            or updated.lesson_id != candidate.lesson_id
            or updated.version != candidate.version
        ):
            state.transition(OrchestrationState.FAILED, reason="memory_returned_invalid_record")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=VerificationFailedError(
                    "Memory returned an invalid lesson record after applying verification.",
                    code=failure_code,
                ),
                candidate=candidate,
                report=report,
                runbook_comparisons=comparisons,
                verification_requested=True,
            )
        if updated.lifecycle_status not in FINAL_LIFECYCLE_STATUSES:
            state.transition(OrchestrationState.FAILED, reason="lifecycle_not_applied")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=VerificationFailedError(
                    "Memory did not move the lesson out of CANDIDATE after a valid verification report.",
                    code=failure_code,
                ),
                candidate=updated,
                report=report,
                runbook_comparisons=comparisons,
                verification_requested=True,
            )

        state.transition(
            OrchestrationState.LIFECYCLE_APPLIED,
            reason=f"lifecycle {updated.lifecycle_status.value}",
        )
        needs_review = updated.lifecycle_status in (
            LessonLifecycleStatus.NEEDS_REVIEW,
            LessonLifecycleStatus.QUARANTINED,
        )
        status = ModeResultStatus.NEEDS_REVIEW if needs_review else ModeResultStatus.COMPLETED
        state.transition(
            OrchestrationState.NEEDS_REVIEW if needs_review else OrchestrationState.COMPLETED,
            reason=f"lifecycle {updated.lifecycle_status.value}",
        )
        limitations: list[str] = list(report.limitations)
        for item in extra_limitations:
            if item not in limitations:
                limitations.append(item)
        return VerificationOutcome(
            candidate=updated,
            report=report,
            lifecycle_status=updated.lifecycle_status,
            status=status,
            runbook_comparisons=comparisons,
            limitations=limitations,
        )


__all__ = [
    "PipelineAbort",
    "SharedVerificationPipeline",
    "VerificationOutcome",
]
