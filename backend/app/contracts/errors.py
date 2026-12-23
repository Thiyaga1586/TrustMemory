"""Structured errors for contracts, API responses and agent runs."""

from __future__ import annotations

from enum import Enum

from pydantic import Field, model_validator

from .base import JsonValue, MediumText, ShortText, StrictModel, Timestamp, utc_now


class ErrorCode(str, Enum):
    # Request / validation
    INVALID_REQUEST = "INVALID_REQUEST"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    RUN_NOT_FOUND = "RUN_NOT_FOUND"
    RUN_CONFLICT = "RUN_CONFLICT"
    RUNBOOK_NOT_FOUND = "RUNBOOK_NOT_FOUND"

    # Registry / permissions
    AGENT_NOT_FOUND = "AGENT_NOT_FOUND"
    DUPLICATE_AGENT = "DUPLICATE_AGENT"
    AGENT_DISABLED = "AGENT_DISABLED"
    ACTION_NOT_PERMITTED = "ACTION_NOT_PERMITTED"
    ACTION_REJECTED = "ACTION_REJECTED"

    # Provider
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    PROVIDER_RATE_LIMITED = "PROVIDER_RATE_LIMITED"
    PROVIDER_AUTH_FAILED = "PROVIDER_AUTH_FAILED"
    PROVIDER_BAD_RESPONSE = "PROVIDER_BAD_RESPONSE"
    INVALID_MODEL_OUTPUT = "INVALID_MODEL_OUTPUT"

    # Dependencies (Member 2 / Member 3)
    MEMORY_DEPENDENCY_UNAVAILABLE = "MEMORY_DEPENDENCY_UNAVAILABLE"
    VERIFICATION_DEPENDENCY_UNAVAILABLE = "VERIFICATION_DEPENDENCY_UNAVAILABLE"
    CANDIDATE_PUBLICATION_FAILED = "CANDIDATE_PUBLICATION_FAILED"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    VERIFICATION_SCOPE_MISMATCH = "VERIFICATION_SCOPE_MISMATCH"
    RUNBOOK_VERIFICATION_FAILED = "RUNBOOK_VERIFICATION_FAILED"

    # Execution
    TOOL_EXECUTION_FAILED = "TOOL_EXECUTION_FAILED"
    TOOL_EXECUTION_TIMEOUT = "TOOL_EXECUTION_TIMEOUT"
    EXTRACTION_ERROR = "EXTRACTION_ERROR"
    INVALID_STATE_TRANSITION = "INVALID_STATE_TRANSITION"
    MAX_TOOL_STEPS_EXCEEDED = "MAX_TOOL_STEPS_EXCEEDED"
    DUPLICATE_ACTION_BLOCKED = "DUPLICATE_ACTION_BLOCKED"
    RUN_TIMEOUT = "RUN_TIMEOUT"
    RUN_CANCELLED = "RUN_CANCELLED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class StructuredError(StrictModel):
    """Public error envelope. Never carries stack traces, secrets or raw upstream bodies."""

    code: ErrorCode
    message: MediumText
    retryable: bool = False
    stage: str | None = Field(default=None, max_length=64)
    correlation_id: ShortText | None = None
    details: dict[str, JsonValue] = Field(default_factory=dict, max_length=12)

    @model_validator(mode="after")
    def _details_are_scalar(self) -> "StructuredError":
        for key, value in self.details.items():
            if not isinstance(value, (str, int, float, bool)) and value is not None:
                raise ValueError(f"error detail '{key}' must be a scalar")
            if isinstance(value, str) and len(value) > 300:
                raise ValueError(f"error detail '{key}' is too long")
        return self


class ErrorResponse(StrictModel):
    """Body returned for every non-2xx API response."""

    error: StructuredError
    correlation_id: ShortText


class AgentExecutionFailure(StrictModel):
    """Typed, sanitised failure recorded on an AgentRun and in its trace."""

    code: ErrorCode
    stage: str = Field(min_length=1, max_length=64)
    message: MediumText
    retryable: bool = False
    trace_sequence_number: int | None = Field(default=None, ge=1)
    occurred_at: Timestamp = Field(default_factory=utc_now)


class ProviderError(StrictModel):
    """Normalised provider failure surfaced by ProviderPort implementations."""

    code: ErrorCode
    message: MediumText
    retryable: bool = False
    http_status: int | None = Field(default=None, ge=100, le=599)
    provider: str = Field(min_length=1, max_length=64)
    model_id: str = Field(min_length=1, max_length=128)
    request_id: ShortText
