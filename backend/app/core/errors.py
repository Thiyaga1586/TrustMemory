"""Typed TrustMemory error hierarchy and mapping to public error envelopes."""

from __future__ import annotations

from typing import Any

from backend.app.contracts.errors import (
    AgentExecutionFailure,
    ErrorCode,
    ErrorResponse,
    StructuredError,
)


class TrustMemoryError(Exception):
    """Base error with a stable public code, HTTP status and safe message."""

    default_code: ErrorCode = ErrorCode.INTERNAL_ERROR
    default_status: int = 500
    default_retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        code: ErrorCode | None = None,
        http_status: int | None = None,
        retryable: bool | None = None,
        stage: str | None = None,
        details: dict[str, Any] | None = None,
        correlation_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.http_status = http_status or self.default_status
        self.retryable = self.default_retryable if retryable is None else retryable
        self.stage = stage
        self.details: dict[str, Any] = details or {}
        self.correlation_id = correlation_id

    def to_failure(self) -> AgentExecutionFailure:
        return AgentExecutionFailure(
            code=self.code,
            stage=self.stage or "FAILED",
            message=self.message[:2000],
            retryable=self.retryable,
            trace_sequence_number=None,
        )


class ValidationProblem(TrustMemoryError):
    default_code = ErrorCode.VALIDATION_ERROR
    default_status = 422


class AgentNotFoundError(TrustMemoryError):
    default_code = ErrorCode.AGENT_NOT_FOUND
    default_status = 404


class DuplicateAgentError(TrustMemoryError):
    default_code = ErrorCode.DUPLICATE_AGENT
    default_status = 409


class AgentDisabledError(TrustMemoryError):
    default_code = ErrorCode.AGENT_DISABLED
    default_status = 403


class ActionNotPermittedError(TrustMemoryError):
    default_code = ErrorCode.ACTION_NOT_PERMITTED
    default_status = 403


class ActionRejectedError(TrustMemoryError):
    default_code = ErrorCode.ACTION_REJECTED
    default_status = 422


class AgentRoleNotAllowedError(TrustMemoryError):
    default_code = ErrorCode.ACTION_NOT_PERMITTED
    default_status = 403


class ProviderUnavailableError(TrustMemoryError):
    default_code = ErrorCode.PROVIDER_UNAVAILABLE
    default_status = 503
    default_retryable = True


class ProviderTimeoutError(TrustMemoryError):
    default_code = ErrorCode.PROVIDER_TIMEOUT
    default_status = 504
    default_retryable = True


class ProviderRateLimitedError(TrustMemoryError):
    default_code = ErrorCode.PROVIDER_RATE_LIMITED
    default_status = 429
    default_retryable = True


class ProviderAuthFailedError(TrustMemoryError):
    default_code = ErrorCode.PROVIDER_AUTH_FAILED
    default_status = 502


class InvalidModelOutputError(TrustMemoryError):
    default_code = ErrorCode.INVALID_MODEL_OUTPUT
    default_status = 502


class MemoryDependencyUnavailableError(TrustMemoryError):
    default_code = ErrorCode.MEMORY_DEPENDENCY_UNAVAILABLE
    default_status = 503
    default_retryable = True


class VerificationDependencyUnavailableError(TrustMemoryError):
    default_code = ErrorCode.VERIFICATION_DEPENDENCY_UNAVAILABLE
    default_status = 503
    default_retryable = True


class CandidatePublicationFailedError(TrustMemoryError):
    default_code = ErrorCode.CANDIDATE_PUBLICATION_FAILED
    default_status = 502


class VerificationFailedError(TrustMemoryError):
    default_code = ErrorCode.VERIFICATION_FAILED
    default_status = 502


class InvalidStateTransitionError(TrustMemoryError):
    default_code = ErrorCode.INVALID_STATE_TRANSITION
    default_status = 500


class ExtractionError(TrustMemoryError):
    default_code = ErrorCode.EXTRACTION_ERROR
    default_status = 422


class RunTimeoutError(TrustMemoryError):
    default_code = ErrorCode.RUN_TIMEOUT
    default_status = 504
    default_retryable = True


class RunCancelledError(TrustMemoryError):
    default_code = ErrorCode.RUN_CANCELLED
    default_status = 409


class RunNotFoundError(TrustMemoryError):
    default_code = ErrorCode.RUN_NOT_FOUND
    default_status = 404


class RunConflictError(TrustMemoryError):
    default_code = ErrorCode.RUN_CONFLICT
    default_status = 409


class ConfigError(TrustMemoryError):
    default_code = ErrorCode.INTERNAL_ERROR
    default_status = 500


def to_error_response(error: TrustMemoryError, *, correlation_id: str) -> ErrorResponse:
    """Build the public error envelope without stack traces or secrets."""
    safe_details: dict[str, Any] = {}
    for key, value in list(error.details.items())[:12]:
        if isinstance(value, (str, int, float, bool)) or value is None:
            safe_details[str(key)[:64]] = value if not isinstance(value, str) else value[:300]
    return ErrorResponse(
        error=StructuredError(
            code=error.code,
            message=error.message[:2000],
            retryable=error.retryable,
            stage=error.stage,
            correlation_id=correlation_id,
            details=safe_details,
        ),
        correlation_id=correlation_id,
    )


def failure_from_error(error: TrustMemoryError, *, stage: str, trace_sequence_number: int | None = None) -> AgentExecutionFailure:
    return AgentExecutionFailure(
        code=error.code,
        stage=stage,
        message=error.message[:2000],
        retryable=error.retryable,
        trace_sequence_number=trace_sequence_number,
    )
