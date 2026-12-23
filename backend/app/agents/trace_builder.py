"""Ordered, contiguous trace event builder for agent runs."""

from __future__ import annotations

import threading
from typing import Any

from backend.app.contracts.enums import AgentStage, TraceEventType
from backend.app.contracts.traces import TraceEvent
from backend.app.contracts.base import utc_now


class ExecutionTraceBuilder:
    """Collects TraceEvents with contiguous sequence numbers starting at 1."""

    def __init__(self, *, run_id: str, agent_id: str, task_id: str, correlation_id: str) -> None:
        self._run_id = run_id
        self._agent_id = agent_id
        self._task_id = task_id
        self._correlation_id = correlation_id
        self._events: list[TraceEvent] = []
        self._lock = threading.Lock()

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._events)

    def add(
        self,
        stage: AgentStage,
        event_type: TraceEventType,
        payload: dict[str, Any] | None = None,
    ) -> TraceEvent:
        with self._lock:
            sequence = len(self._events) + 1
            if sequence > 200:
                raise ValueError("an agent run may record at most 200 trace events")
            event = TraceEvent(
                event_id=f"evt_{self._run_id}_{sequence:03d}"[:128],
                run_id=self._run_id,
                agent_id=self._agent_id,
                task_id=self._task_id,
                stage=stage,
                event_type=event_type,
                timestamp=utc_now(),
                payload=dict(payload or {}),
                sequence_number=sequence,
                correlation_id=self._correlation_id,
            )
            self._events.append(event)
            return event

    def events(self) -> list[TraceEvent]:
        with self._lock:
            return list(self._events)


__all__ = ["ExecutionTraceBuilder"]
