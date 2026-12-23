"""Member 3 adapter error helpers."""

from __future__ import annotations

from backend.app.contracts.errors import ErrorCode
from backend.app.ports.base import PortConflictError, PortError, PortTimeoutError, PortUnavailableError, PortValidationError


class VerificationAdapterError(PortError):
    """Base error raised by a Member 3 verification/execution adapter."""

    def __init__(
        self,
        message: str,
        *,
        code: ErrorCode = ErrorCode.VERIFICATION_DEPENDENCY_UNAVAILABLE,
        retryable: bool = False,
    ) -> None:
        super().__init__(message, code=code, retryable=retryable)


def verification_unavailable(
    message: str = "Verification dependency is unavailable.",
) -> PortUnavailableError:
    return PortUnavailableError(
        message,
        code=ErrorCode.VERIFICATION_DEPENDENCY_UNAVAILABLE,
        retryable=True,
    )


def verification_timeout(message: str = "Verification dependency timed out.") -> PortTimeoutError:
    return PortTimeoutError(
        message,
        code=ErrorCode.VERIFICATION_FAILED,
        retryable=True,
    )


def verification_validation(
    message: str,
    *,
    code: ErrorCode = ErrorCode.VERIFICATION_FAILED,
) -> PortValidationError:
    return PortValidationError(message, code=code)


def verification_conflict(
    message: str,
    *,
    code: ErrorCode = ErrorCode.VERIFICATION_FAILED,
) -> PortConflictError:
    return PortConflictError(message, code=code)


__all__ = [
    "VerificationAdapterError",
    "verification_conflict",
    "verification_timeout",
    "verification_unavailable",
    "verification_validation",
]
