"""Protocol adapter aliases for the FAKE verification/execution clients."""

from __future__ import annotations

from .fake_action_executor import FakeActionExecutor
from .fake_verifier_client import FakeVerifierClient

VerifierAdapter = FakeVerifierClient
ActionExecutorAdapter = FakeActionExecutor

__all__ = ["ActionExecutorAdapter", "VerifierAdapter"]
