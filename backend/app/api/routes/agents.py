"""Specialist agent registry endpoints: list, inspect, enable and disable."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from backend.app.api.dependencies import get_container
from backend.app.contracts.agents import AgentProfile
from backend.app.contracts.base import Identifier, StrictModel
from backend.app.orchestration.dependency_container import DependencyContainer

router = APIRouter(prefix="/agents", tags=["agents"])


def _authorize_agent_toggle(request: Request, container: DependencyContainer) -> None:
    if container.settings.dependency_mode != "live":
        return
    from backend.app.memory.api.security import Role, get_principal, require_roles

    principal = get_principal(request)
    require_roles(principal, Role.CURATOR, Role.ADMIN, action="Enable or disable a specialist agent")


class AgentListResponse(StrictModel):
    """GET /api/v1/agents response."""

    agents: list[AgentProfile]
    count: int


class AgentStateResponse(StrictModel):
    """POST /api/v1/agents/{agent_id}/enable|disable response."""

    agent_id: Identifier
    enabled: bool
    agent: AgentProfile


@router.get("", response_model=AgentListResponse, summary="List specialist agents")
def list_agents(container: DependencyContainer = Depends(get_container)) -> AgentListResponse:
    agents = container.registry.list_agents()
    return AgentListResponse(agents=agents, count=len(agents))


@router.get("/{agent_id}", response_model=AgentProfile, summary="Get one specialist agent")
def get_agent(agent_id: str, container: DependencyContainer = Depends(get_container)) -> AgentProfile:
    return container.registry.get(agent_id)


@router.post(
    "/{agent_id}/enable",
    response_model=AgentStateResponse,
    summary="Enable a specialist agent for execution",
)
def enable_agent(
    agent_id: str, http_request: Request, container: DependencyContainer = Depends(get_container)
) -> AgentStateResponse:
    _authorize_agent_toggle(http_request, container)
    agent = container.registry.set_enabled(agent_id, True)
    return AgentStateResponse(agent_id=agent.agent_id, enabled=agent.enabled, agent=agent)


@router.post(
    "/{agent_id}/disable",
    response_model=AgentStateResponse,
    summary="Disable a specialist agent for execution",
)
def disable_agent(
    agent_id: str, http_request: Request, container: DependencyContainer = Depends(get_container)
) -> AgentStateResponse:
    _authorize_agent_toggle(http_request, container)
    agent = container.registry.set_enabled(agent_id, False)
    return AgentStateResponse(agent_id=agent.agent_id, enabled=agent.enabled, agent=agent)


__all__ = ["AgentListResponse", "AgentStateResponse", "router"]
