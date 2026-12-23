"""Member 2 memory dependency adapters (deterministic fake for offline tests/demos)."""

from .exceptions import MemoryAdapterError, memory_unavailable
from .fake_memory_client import (
    FAKE_MEMORY_ADAPTER,
    FAKE_MEMORY_SNAPSHOT,
    FakeMemoryAdapter,
    check_lesson_scope,
)
from .protocol_adapter import MemoryAdapter

__all__ = [
    "FAKE_MEMORY_ADAPTER",
    "FAKE_MEMORY_SNAPSHOT",
    "FakeMemoryAdapter",
    "MemoryAdapter",
    "MemoryAdapterError",
    "check_lesson_scope",
    "memory_unavailable",
]
