"""Member 2 adapter error helpers."""

from __future__ import annotations

from backend.app.contracts.errors import ErrorCode
from backend.app.ports.base import PortConflictError, PortError, PortNotFoundError, PortUnavailableError, PortValidationError


class MemoryAdapterError(PortError):
    """Base error raised by a Member 2 memory adapter."""

    def __init__(self, message: str, *, code: ErrorCode = ErrorCode.MEMORY_DEPENDENCY_UNAVAILABLE) -> None:
        super().__init__(message, code=code)


def memory_unavailable(message: str = "Memory dependency is unavailable.") -> PortUnavailableError:
    return PortUnavailableError(message, code=ErrorCode.MEMORY_DEPENDENCY_UNAVAILABLE, retryable=True)


def memory_conflict(message: str, *, code: ErrorCode = ErrorCode.VERIFICATION_FAILED) -> PortConflictError:
    return PortConflictError(message, code=code)


def memory_not_found(message: str) -> PortNotFoundError:
    return PortNotFoundError(message, code=ErrorCode.INVALID_REQUEST)


def memory_validation(message: str) -> PortValidationError:
    return PortValidationError(message, code=ErrorCode.VALIDATION_ERROR)


__all__ = [
    "MemoryAdapterError",
    "memory_conflict",
    "memory_not_found",
    "memory_unavailable",
    "memory_validation",
]
