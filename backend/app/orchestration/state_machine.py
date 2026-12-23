"""Explicit orchestration state machine with auditable transition history."""

from __future__ import annotations

import threading
from enum import Enum

from backend.app.contracts.base import utc_now
from backend.app.contracts.modes import StateTransitionRecord
from backend.app.core.errors import InvalidStateTransitionError


class OrchestrationState(str, Enum):
    RECEIVED = "RECEIVED"
    CONTEXT_VALIDATED = "CONTEXT_VALIDATED"
    STARTER_PACK_LOADED = "STARTER_PACK_LOADED"
    AGENT_REASONING = "AGENT_REASONING"
    ACTION_VALIDATED = "ACTION_VALIDATED"
    ACTION_EXECUTED = "ACTION_EXECUTED"
    TRACE_RECORDED = "TRACE_RECORDED"
    EXPERIENCE_EXTRACTED = "EXPERIENCE_EXTRACTED"
    CANDIDATE_PUBLISHED = "CANDIDATE_PUBLISHED"
    VERIFICATION_REQUESTED = "VERIFICATION_REQUESTED"
    VERIFICATION_RECEIVED = "VERIFICATION_RECEIVED"
    LIFECYCLE_APPLIED = "LIFECYCLE_APPLIED"
    COMPLETED = "COMPLETED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"


TERMINAL_STATES = frozenset(
    {
        OrchestrationState.COMPLETED,
        OrchestrationState.NEEDS_REVIEW,
        OrchestrationState.FAILED,
        OrchestrationState.CANCELLED,
        OrchestrationState.DEPENDENCY_UNAVAILABLE,
    }
)

ALLOWED_TRANSITIONS: dict[OrchestrationState, frozenset[OrchestrationState]] = {
    OrchestrationState.RECEIVED: frozenset({OrchestrationState.CONTEXT_VALIDATED, OrchestrationState.FAILED}),
    OrchestrationState.CONTEXT_VALIDATED: frozenset(
        {
            OrchestrationState.STARTER_PACK_LOADED,
            OrchestrationState.AGENT_REASONING,
            OrchestrationState.EXPERIENCE_EXTRACTED,
            OrchestrationState.CANDIDATE_PUBLISHED,
            OrchestrationState.VERIFICATION_REQUESTED,
            OrchestrationState.FAILED,
            OrchestrationState.DEPENDENCY_UNAVAILABLE,
        }
    ),
    OrchestrationState.STARTER_PACK_LOADED: frozenset(
        {
            OrchestrationState.AGENT_REASONING,
            OrchestrationState.EXPERIENCE_EXTRACTED,  # handoff without an agent run
            OrchestrationState.FAILED,
            OrchestrationState.DEPENDENCY_UNAVAILABLE,
        }
    ),
    OrchestrationState.AGENT_REASONING: frozenset(
        {
            OrchestrationState.ACTION_VALIDATED,
            OrchestrationState.TRACE_RECORDED,
            OrchestrationState.FAILED,
            OrchestrationState.DEPENDENCY_UNAVAILABLE,
            OrchestrationState.CANCELLED,
        }
    ),
    OrchestrationState.ACTION_VALIDATED: frozenset(
        {
            OrchestrationState.ACTION_EXECUTED,
            OrchestrationState.FAILED,
            OrchestrationState.CANCELLED,
        }
    ),
    OrchestrationState.ACTION_EXECUTED: frozenset(
        {
            OrchestrationState.TRACE_RECORDED,
            OrchestrationState.FAILED,
        }
    ),
    OrchestrationState.TRACE_RECORDED: frozenset(
        {
            OrchestrationState.EXPERIENCE_EXTRACTED,
            OrchestrationState.CANDIDATE_PUBLISHED,
            OrchestrationState.VERIFICATION_REQUESTED,
            OrchestrationState.COMPLETED,
            OrchestrationState.FAILED,
            OrchestrationState.DEPENDENCY_UNAVAILABLE,
        }
    ),
    OrchestrationState.EXPERIENCE_EXTRACTED: frozenset(
        {
            OrchestrationState.CANDIDATE_PUBLISHED,
            OrchestrationState.VERIFICATION_REQUESTED,
            OrchestrationState.COMPLETED,
            OrchestrationState.FAILED,
            OrchestrationState.DEPENDENCY_UNAVAILABLE,
        }
    ),
    OrchestrationState.CANDIDATE_PUBLISHED: frozenset(
        {
            OrchestrationState.VERIFICATION_REQUESTED,
            OrchestrationState.COMPLETED,
            OrchestrationState.FAILED,
            OrchestrationState.DEPENDENCY_UNAVAILABLE,
        }
    ),
    OrchestrationState.VERIFICATION_REQUESTED: frozenset(
        {
            OrchestrationState.VERIFICATION_RECEIVED,
            OrchestrationState.FAILED,
            OrchestrationState.DEPENDENCY_UNAVAILABLE,
        }
    ),
    OrchestrationState.VERIFICATION_RECEIVED: frozenset(
        {
            OrchestrationState.LIFECYCLE_APPLIED,
            OrchestrationState.FAILED,
            OrchestrationState.DEPENDENCY_UNAVAILABLE,
            OrchestrationState.COMPLETED,  # runbook review without a lesson
        }
    ),
    OrchestrationState.LIFECYCLE_APPLIED: frozenset(
        {
            OrchestrationState.COMPLETED,
            OrchestrationState.NEEDS_REVIEW,
        }
    ),
    **{terminal: frozenset() for terminal in TERMINAL_STATES},
}


class OrchestrationStateMachine:
    """Tracks one mode execution's state and validates every transition."""

    def __init__(self, *, mode: str) -> None:
        self._state = OrchestrationState.RECEIVED
        self._mode = mode
        self._history: list[StateTransitionRecord] = []
        self._lock = threading.Lock()

    @property
    def state(self) -> OrchestrationState:
        with self._lock:
            return self._state

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    def allowed_next(self) -> frozenset[OrchestrationState]:
        return ALLOWED_TRANSITIONS[self.state]

    def transition(self, to_state: OrchestrationState, *, reason: str | None = None) -> StateTransitionRecord:
        with self._lock:
            if self._state in TERMINAL_STATES:
                raise InvalidStateTransitionError(
                    f"Cannot transition from terminal state {self._state.value} to {to_state.value}.",
                    details={"from_state": self._state.value, "to_state": to_state.value},
                )
            if to_state not in ALLOWED_TRANSITIONS[self._state]:
                raise InvalidStateTransitionError(
                    f"Invalid orchestration transition {self._state.value} -> {to_state.value} in mode {self._mode}.",
                    details={"from_state": self._state.value, "to_state": to_state.value},
                )
            record = StateTransitionRecord(
                from_state=self._state.value,
                to_state=to_state.value,
                at=utc_now(),
                reason=(reason[:240] if reason else None),
            )
            if len(self._history) >= 80:
                raise InvalidStateTransitionError("Orchestration state history limit exceeded.")
            self._history.append(record)
            self._state = to_state
            return record

    def history(self) -> list[StateTransitionRecord]:
        with self._lock:
            return list(self._history)


__all__ = [
    "ALLOWED_TRANSITIONS",
    "OrchestrationState",
    "OrchestrationStateMachine",
    "TERMINAL_STATES",
]
