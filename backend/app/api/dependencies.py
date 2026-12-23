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


__all__ = ["get_app_settings", "get_container"]
