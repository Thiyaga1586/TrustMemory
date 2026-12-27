"""Execution context dataclasses used by the agent runtime."""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.app.contracts.enums import ExecutionMode, ProviderMode
from backend.app.contracts.retrieval import StarterPack


@dataclass
class ModelCallState:
    """Mutable accounting for provider calls made during one agent run."""

    request_ids: list[str] = field(default_factory=list)
    total_model_calls: int = 0
    repair_attempts: int = 0
    latency_ms: float = 0.0
    provider: str = ""
    model_id: str = ""
    provider_mode: ProviderMode | None = None
    adapter: str = ""
    request_counter: int = 0

    def record_request_id(self, request_id: str) -> None:
        if len(self.request_ids) < 20:
            self.request_ids.append(request_id)


@dataclass(frozen=True)
class AgentRuntimeInvocation:
    """Immutable arguments describing one runtime invocation."""

    agent_id: str
    task_id: str
    run_id: str
    correlation_id: str
    mode: ExecutionMode
    idempotency_key: str
    starter_pack: StarterPack | None = None
    max_tool_steps: int = 3
    timeout_seconds: float = 30.0


__all__ = ["AgentRuntimeInvocation", "ModelCallState"]
