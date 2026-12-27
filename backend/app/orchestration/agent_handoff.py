"""Explicit cold-start hand-off between specialist agents.

A hand-off carries only the shared, trusted task context. The receiving agent never
inherits the sender's private episodic experience; it starts cold and may only draw
on collective memory through the approved ``MemoryPort`` starter-pack path.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.app.agents.registry import AgentRegistry
from backend.app.agents.safety import safe_identifier, stable_key
from backend.app.contracts.enums import AgentRole
from backend.app.contracts.modes import (
    ExecutionPolicy,
    Mode2Request,
    ModeResult,
)
from backend.app.contracts.retrieval import task_context_hash
from backend.app.contracts.tasks import TaskContext
from backend.app.core.errors import AgentRoleNotAllowedError

from .modes import ModeService


@dataclass(frozen=True)
class HandoffRecord:
    """Audit record of one specialist-to-specialist hand-off."""

    handoff_id: str
    from_agent_id: str | None
    to_agent_id: str
    task_id: str
    task_context_hash: str
    private_memory_carried: bool = False
    notes: list[str] = field(default_factory=list)


class AgentHandoffService:
    """Hands a task to another specialist with a guaranteed cold start."""

    def __init__(self, *, registry: AgentRegistry, mode_service: ModeService) -> None:
        self.registry = registry
        self.mode_service = mode_service

    def handoff_to_agent(
        self,
        agent_id: str,
        task: TaskContext,
        *,
        from_agent_id: str | None = None,
        execution_policy: ExecutionPolicy | None = None,
        idempotency_key: str | None = None,
        request_id: str | None = None,
    ) -> tuple[HandoffRecord, ModeResult]:
        target = self.registry.get_for_execution(agent_id)
        if target.role is AgentRole.RUNBOOK_ADVERSARIAL_REVIEW:
            raise AgentRoleNotAllowedError(
                "Agent Gamma is a review-only specialist with no permitted actions; "
                "a hand-off cannot route execution to it.",
                details={"agent_id": target.agent_id},
            )
        policy = execution_policy or ExecutionPolicy()
        request = Mode2Request(
            request_id=request_id,
            task=task,
            agent_id=target.agent_id,
            execution_policy=policy,
            idempotency_key=idempotency_key
            or stable_key(
                "handoff",
                from_agent_id or "none",
                target.agent_id,
                task.task_id,
                task_context_hash(task),
            ),
        )
        result = self.mode_service.solve_and_verify(request)
        record = HandoffRecord(
            handoff_id=safe_identifier(
                "handoff_", f"{from_agent_id or 'none'}_{target.agent_id}_{result.request_id}"
            ),
            from_agent_id=from_agent_id,
            to_agent_id=target.agent_id,
            task_id=task.task_id,
            task_context_hash=task_context_hash(task),
            private_memory_carried=False,
            notes=[
                "Cold start: the receiving agent inherits no private experience from the sender.",
                "Only the shared task context and its own collective-memory starter pack are used.",
                "The hand-off ran as an independent Mode 2 solve-and-verify run with a fresh run_id.",
            ],
        )
        return record, result


__all__ = ["AgentHandoffService", "HandoffRecord"]
