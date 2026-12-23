"""Cross-cutting orchestration policies: report validation, simulation fail-closed."""

from __future__ import annotations

from backend.app.adapters.memory.fake_memory_client import check_lesson_scope
from backend.app.contracts.enums import ProviderMode
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.tasks import TaskContext
from backend.app.contracts.verification import (
    RunbookReference,
    VerificationReport,
)
from backend.app.core.config import Settings
from backend.app.core.errors import (
    VerificationDependencyUnavailableError,
    VerificationFailedError,
)


def enforce_report_mode(report: VerificationReport, settings: Settings) -> None:
    """Production must fail closed on simulated verification reports.

    A FAKE report is only acceptable when the application is not running in production.
    """
    if settings.is_production and (
        report.verifier_mode is ProviderMode.FAKE or report.is_simulated
    ):
        raise VerificationDependencyUnavailableError(
            "Production mode refuses simulated (FAKE) verification reports; failing closed.",
            retryable=False,
        )


def validate_verification_report(
    report: VerificationReport,
    candidate: LessonRecord,
    *,
    expected_policy_version: str,
    runbook_error_code: bool = False,
) -> None:
    """Validate that a verifier report is bound to ``candidate`` and covers every claim.

    Raises VerificationFailedError with a specific ErrorCode on mismatch.
    """
    if not isinstance(report, VerificationReport):  # pragma: no cover - defensive
        raise VerificationFailedError("Verifier did not return a VerificationReport.")
    if report.lesson_id != candidate.lesson_id:
        raise VerificationFailedError(
            "Verification report lesson_id does not match the candidate lesson "
            f"({report.lesson_id} != {candidate.lesson_id}).",
            code=__verification_code(runbook_error_code),
        )
    if report.lesson_version != candidate.version:
        raise VerificationFailedError(
            "Verification report lesson_version does not match the candidate version "
            f"({report.lesson_version} != {candidate.version}).",
            code=__verification_code(runbook_error_code),
        )
    if report.policy_version != expected_policy_version:
        raise VerificationFailedError(
            "Verification report policy_version does not match the active verification policy.",
            code=__verification_code(runbook_error_code),
        )
    claim_ids = {claim.claim_id for claim in candidate.draft.claims}
    assessed = [assessment.claim_id for assessment in report.claim_assessments]
    if len(set(assessed)) != len(assessed):
        raise VerificationFailedError(
            "Verification report contains duplicate claim assessments.",
            code=__verification_code(runbook_error_code),
        )
    if set(assessed) != claim_ids:
        missing = sorted(claim_ids - set(assessed))
        extra = sorted(set(assessed) - claim_ids)
        raise VerificationFailedError(
            "Verification report must assess every lesson claim exactly once "
            f"(missing={missing[:4]}, extra={extra[:4]}).",
            code=__verification_code(runbook_error_code),
        )


def __verification_code(runbook: bool):
    from backend.app.contracts.errors import ErrorCode

    return ErrorCode.RUNBOOK_VERIFICATION_FAILED if runbook else ErrorCode.VERIFICATION_FAILED


def runbook_is_trusted_reference(runbook: RunbookReference) -> bool:
    """Runbook inputs must be curated registry references with a content hash."""
    return (
        isinstance(runbook, RunbookReference)
        and runbook.source == "CURATED_RUNBOOK_REGISTRY"
        and len(runbook.content_hash) == 64
    )


def lesson_scope_compatible(draft: LessonDraft, task: TaskContext) -> tuple[bool, str]:
    return check_lesson_scope(draft, task)


__all__ = [
    "enforce_report_mode",
    "lesson_scope_compatible",
    "runbook_is_trusted_reference",
    "validate_verification_report",
]
