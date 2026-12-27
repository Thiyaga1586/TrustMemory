"""LLM provider boundary used by every specialist agent."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from backend.app.contracts.providers import ProviderRequest, ProviderResponse
from .base import DependencyDescriptor


@runtime_checkable
class ProviderPort(Protocol):
    """Provider-independent structured generation interface.

    Implementations handle transport concerns: timeouts, bounded retries on transient
    failures, rate-limit backoff, JSON-object extraction and error normalisation.
    Schema validation into concrete response models happens in the runtime's
    response parser so invalid output is traced consistently.
    """

    def generate_structured(self, request: ProviderRequest) -> ProviderResponse:
        """Return a structured response or raise ``ProviderCallError``/``PortError``."""
        ...

    def describe(self) -> DependencyDescriptor:
        """Return an honest label (FAKE or LIVE) for this provider."""
        ...


__all__ = ["ProviderPort"]
