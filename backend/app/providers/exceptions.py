"""Normalised provider failures shared by FakeProvider and OpenAI-compatible adapter."""

from __future__ import annotations

from backend.app.contracts.errors import ErrorCode
from backend.app.core.errors import TrustMemoryError


class ProviderCallError(TrustMemoryError):
    """Base provider failure. Messages are sanitised; no raw upstream bodies."""

    default_code = ErrorCode.PROVIDER_UNAVAILABLE
    default_status = 503

    def __init__(
        self,
        message: str,
        *,
        request_id: str,
        provider: str,
        model_id: str,
        attempts: int = 1,
        retryable: bool | None = None,
        http_status: int | None = None,
        diagnostic_reference: str | None = None,
    ) -> None:
        super().__init__(
            message,
            retryable=retryable,
            details={"request_id": request_id, "attempts": attempts, "http_status": http_status}
            if http_status is not None
            else {"request_id": request_id, "attempts": attempts},
        )
        self.request_id = request_id
        self.provider = provider
        self.model_id = model_id
        self.attempts = attempts
        self.http_status = http_status
        self.diagnostic_reference = diagnostic_reference


class ProviderTimeoutCallError(ProviderCallError):
    default_code = ErrorCode.PROVIDER_TIMEOUT
    default_status = 504
    default_retryable = True


class ProviderRateLimitedCallError(ProviderCallError):
    default_code = ErrorCode.PROVIDER_RATE_LIMITED
    default_status = 429
    default_retryable = True


class ProviderAuthCallError(ProviderCallError):
    default_code = ErrorCode.PROVIDER_AUTH_FAILED
    default_status = 502
    default_retryable = False


class ProviderUnavailableCallError(ProviderCallError):
    default_code = ErrorCode.PROVIDER_UNAVAILABLE
    default_status = 503
    default_retryable = True


class ProviderBadResponseCallError(ProviderCallError):
    default_code = ErrorCode.PROVIDER_BAD_RESPONSE
    default_status = 502
    default_retryable = False


class ProviderNotConfiguredError(ProviderCallError):
    default_code = ErrorCode.PROVIDER_UNAVAILABLE
    default_status = 503
    default_retryable = False


class ProviderGenerationCallError(ProviderBadResponseCallError):
    """Upstream generation failed JSON validation for an otherwise valid request."""

    default_retryable = True


__all__ = [
    "ProviderAuthCallError",
    "ProviderBadResponseCallError",
    "ProviderCallError",
    "ProviderNotConfiguredError",
    "ProviderRateLimitedCallError",
    "ProviderTimeoutCallError",
    "ProviderUnavailableCallError",
]
