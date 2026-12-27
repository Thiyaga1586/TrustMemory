"""Protocol adapter alias for the FAKE memory client."""

from __future__ import annotations

from .fake_memory_client import FakeMemoryAdapter

#: Public adapter name used by orchestration wiring.
MemoryAdapter = FakeMemoryAdapter

__all__ = ["MemoryAdapter"]
