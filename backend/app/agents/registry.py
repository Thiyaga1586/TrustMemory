"""Thread-safe agent registry enforcing identity and permission rules."""

from __future__ import annotations

import threading
from typing import Iterable

from backend.app.contracts.agents import AgentProfile
from backend.app.contracts.enums import ActionName
from backend.app.core.errors import (
    ActionNotPermittedError,
    AgentDisabledError,
    AgentNotFoundError,
    DuplicateAgentError,
    ValidationProblem,
)
from .profiles import builtin_profiles


class AgentRegistry:
    """Single source of truth for specialist agent profiles and permissions."""

    def __init__(self, profiles: Iterable[AgentProfile] = ()) -> None:
        self._agents: dict[str, AgentProfile] = {}
        self._lock = threading.RLock()
        for profile in profiles:
            self.register(profile)

    @classmethod
    def with_builtin_agents(cls) -> "AgentRegistry":
        return cls(builtin_profiles())

    def register(self, profile: AgentProfile) -> AgentProfile:
        if not isinstance(profile, AgentProfile):
            raise ValidationProblem("register() requires a validated AgentProfile instance.")
        with self._lock:
            if profile.agent_id in self._agents:
                raise DuplicateAgentError(
                    f"Agent '{profile.agent_id}' is already registered.",
                    details={"agent_id": profile.agent_id},
                )
            self._agents[profile.agent_id] = profile
            return profile

    def get(self, agent_id: str) -> AgentProfile:
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise AgentNotFoundError("A non-empty agent_id is required.")
        with self._lock:
            profile = self._agents.get(agent_id)
        if profile is None:
            raise AgentNotFoundError(
                f"Agent '{agent_id}' is not registered.",
                details={"agent_id": agent_id[:64]},
            )
        return profile

    def get_for_execution(self, agent_id: str) -> AgentProfile:
        """Resolve an agent and require that it is enabled."""
        profile = self.get(agent_id)
        if not profile.enabled:
            raise AgentDisabledError(
                f"Agent '{agent_id}' is disabled and cannot execute.",
                details={"agent_id": agent_id},
            )
        return profile

    def is_registered(self, agent_id: str) -> bool:
        with self._lock:
            return isinstance(agent_id, str) and agent_id in self._agents

    def list_agents(self) -> list[AgentProfile]:
        with self._lock:
            return [self._agents[agent_id] for agent_id in sorted(self._agents)]

    def set_enabled(self, agent_id: str, enabled: bool) -> AgentProfile:
        with self._lock:
            profile = self.get(agent_id)
            updated_payload = profile.model_dump(mode="json")
            updated_payload["enabled"] = bool(enabled)
            updated = AgentProfile.model_validate(updated_payload)
            self._agents[agent_id] = updated
            return updated

    def validate_agent_permissions(self, agent_id: str, action_id: ActionName | str) -> None:
        """Validate that an enabled agent is permitted to execute ``action_id``.

        Unknown agent -> AgentNotFoundError; disabled agent -> AgentDisabledError;
        unknown or non-permitted action -> ActionNotPermittedError.
        """
        profile = self.get_for_execution(agent_id)
        if isinstance(action_id, ActionName):
            action = action_id
        else:
            try:
                action = ActionName(str(action_id))
            except ValueError:
                raise ActionNotPermittedError(
                    f"Action '{str(action_id)[:64]}' is not an allow-listed action.",
                    details={"agent_id": agent_id},
                ) from None
        if action not in profile.permitted_action_ids:
            raise ActionNotPermittedError(
                f"Agent '{agent_id}' is not permitted to execute action '{action.value}'.",
                details={"agent_id": agent_id, "action_id": action.value},
            )


__all__ = ["AgentRegistry"]
