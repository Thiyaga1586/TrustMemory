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


def authorize_live_run(request: Request, agent_id: str | None = None) -> str | None:
    """Apply existing memory credentials to orchestration that can read/write live memory."""
    if get_container(request).settings.dependency_mode != "live":
        return None
    from backend.app.memory.api.security import Role, get_principal, require_own_agent, require_roles

    principal = get_principal(request)
    if agent_id is not None:
        require_own_agent(principal, agent_id, action="Execute or inspect an agent run")
    else:
        require_roles(principal, Role.VERIFIER, Role.CURATOR, action="Submit a lesson for verification")
    return principal.principal_id


__all__ = ["get_app_settings", "get_container"]


def mode_service_for(container: DependencyContainer, provider_route: str):
    """Select only server-configured inference routes, retaining shared services."""
    if provider_route == "groq":
        from backend.app.orchestration.dependency_container import build_container
        from backend.app.core.errors import ConfigError
        routes = getattr(container.provider, "routes", [])
        if not routes or routes[0][0] != "groq":
            raise ConfigError("The configured provider does not offer a Groq route.")
        return build_container(container.settings, provider=routes[0][2].with_retry_limit(2), memory=container.memory,
                               verifier=container.verifier, registry=container.registry,
                               lineage_store=container.lineage_store).mode_service
    implementation = container.provider.describe().implementation
    if provider_route == "auto" and implementation not in {"OllamaProvider", "LiveFallbackProvider"}:
        return container.mode_service
    import os
    from backend.app.orchestration.dependency_container import build_container
    from backend.app.providers.llm_provider import OpenAICompatibleProvider
    provider = container.provider if provider_route == "auto" else OpenAICompatibleProvider(
        api_key="ollama",
        base_url=os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/") + "/v1",
        model_id=os.environ.get("OLLAMA_MODEL", "qwen3.5:9b"),
        timeout_seconds=120, max_retries=0, max_output_tokens=2400, local_ollama=True,
    )
    from dataclasses import replace
    from backend.app.agents.registry import AgentRegistry
    # Local prompt processing is slower than hosted inference. Preserve permissions
    # and enablement, but allow the bounded two-call reasoning/interpretation flow.
    local_registry = AgentRegistry(profile.model_copy(update={"timeout_seconds": 300.0})
                                   for profile in container.registry.list_agents())
    settings = replace(container.settings, agent_timeout_seconds=300.0)
    return build_container(settings, provider=provider, memory=container.memory,
                           verifier=container.verifier, registry=local_registry,
                           lineage_store=container.lineage_store).mode_service
