"""Bounded in-memory registry of run responses (Member 1 only, no Member 2 storage)."""

from __future__ import annotations

import threading

from backend.app.contracts.modes import RunResponse
from backend.app.core.errors import RunNotFoundError


class RunManager:
    """Stores RunResponse records by run_id with a bounded FIFO cache."""

    def __init__(self, *, max_entries: int = 500) -> None:
        self._max_entries = max(1, int(max_entries))
        self._runs: dict[str, RunResponse] = {}
        self._lock = threading.RLock()

    def save(self, response: RunResponse) -> RunResponse:
        with self._lock:
            self._runs[response.run_id] = response
            while len(self._runs) > self._max_entries:
                oldest = next(iter(self._runs))
                del self._runs[oldest]
        return response

    def get(self, run_id: str) -> RunResponse:
        with self._lock:
            response = self._runs.get(run_id)
        if response is None:
            raise RunNotFoundError(
                f"Run '{str(run_id)[:64]}' was not found in the Member 1 in-memory run registry.",
                details={"run_id": str(run_id)[:64]},
            )
        return response

    def list_run_ids(self) -> list[str]:
        with self._lock:
            return list(self._runs)

    def clear(self) -> None:
        with self._lock:
            self._runs.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._runs)


__all__ = ["RunManager"]
