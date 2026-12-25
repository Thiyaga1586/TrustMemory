"""FastAPI dependency providers for Member 1 routes."""

from __future__ import annotations

from fastapi import Request

from backend.app.core.config import Settings
from backend.app.orchestration.dependency_container import DependencyContainer


def get_container(request: Request) -> DependencyContainer:
    """Return the application's wired dependency container."""
    container = getattr(request.app.state, "container", None)
    if not isinstance(container, DependencyContainer):
        raise RuntimeError("Application dependency container is not initialised.")
    return container


def get_app_settings(request: Request) -> Settings:
    return get_container(request).settings


def authorize_live_run(request: Request, agent_id: str | None = None) -> None:
    """Apply existing memory credentials to orchestration that can read/write live memory."""
    if get_container(request).settings.dependency_mode != "live":
        return
    from backend.app.memory.api.security import Role, get_principal, require_own_agent, require_roles

    principal = get_principal(request)
    if agent_id is not None:
        require_own_agent(principal, agent_id, action="Execute or inspect an agent run")
    else:
        require_roles(principal, Role.VERIFIER, Role.CURATOR, action="Submit a lesson for verification")


__all__ = ["get_app_settings", "get_container"]
