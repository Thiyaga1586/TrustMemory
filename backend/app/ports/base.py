"""Port primitives shared by every dependency boundary."""

from __future__ import annotations

from typing import Literal

from pydantic import model_validator

from backend.app.contracts.base import ShortText, StrictModel
from backend.app.contracts.enums import ProviderMode
from backend.app.contracts.errors import ErrorCode


class PortError(Exception):
    """Typed, sanitised error raised by any port implementation.

    ``message`` is safe to show to clients. Adapters must not put stack traces,
    credentials or raw upstream bodies into it.
    """

    def __init__(
        self,
        message: str,
        *,
        code: ErrorCode,
        retryable: bool = False,
        stage: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.retryable = retryable
        self.stage = stage


class PortUnavailableError(PortError):
    """Dependency is not configured, not reachable, or unavailable in this mode."""


class PortTimeoutError(PortError):
    """Dependency call timed out."""


class PortValidationError(PortError):
    """Dependency returned data that violates the shared contracts."""


class PortConflictError(PortError):
    """Dependency detected a conflict (idempotency, stale version, invalid transition)."""


class PortNotFoundError(PortError):
    """Requested object does not exist in the dependency."""


class DependencyDescriptor(StrictModel):
    """Honest label describing which adapter currently backs a port."""

    dependency: Literal["memory", "verification", "action_executor", "provider"]
    implementation: ShortText
    mode: ProviderMode
    is_simulated: bool
    notes: str = ""

    @model_validator(mode="after")
    def _validate(self) -> "DependencyDescriptor":
        if self.mode is ProviderMode.FAKE and not self.is_simulated:
            raise ValueError("FAKE dependency descriptors must set is_simulated=True")
        if self.is_simulated and self.mode is not ProviderMode.FAKE:
            raise ValueError("is_simulated=True requires mode=FAKE")
        return self
