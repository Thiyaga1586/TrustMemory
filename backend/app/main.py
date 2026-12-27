"""FastAPI application for TrustMemory Member 1 (agent orchestration subsystem).

Run locally with::

    uvicorn backend.app.main:app --reload --port 8000

Every non-2xx response uses the shared ``ErrorResponse`` envelope and carries a
correlation ID (also returned as the ``X-Correlation-ID`` header). Secrets are never
returned by any endpoint.
"""

from __future__ import annotations

import re
import time
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import Field, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.app.api.routes import agents, modes, tasks, verification, evaluation, demo, providers, transfer
from backend.app.memory.api import router as memory_router
from backend.app.contracts.base import StrictModel
from backend.app.contracts.enums import ProviderMode
from backend.app.contracts.errors import ErrorCode
from backend.app.core.config import Settings, get_settings
from backend.app.core.errors import TrustMemoryError, to_error_response
from backend.app.core.logging import CORRELATION_ID, configure_logging, get_logger
from backend.app.orchestration.dependency_container import DependencyContainer, build_container

logger = get_logger("api")

_CORRELATION_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,63}$")
_SERVICE_NAME = "trustmemory-member1"


class HealthResponse(StrictModel):
    """GET /health and GET /api/v1/health response."""

    status: str = "ok"
    service: str = _SERVICE_NAME
    app_env: str
    provider: str
    provider_mode: ProviderMode
    simulated_dependencies: bool
    verification_policy_version: str


class DependenciesResponse(StrictModel):
    """GET /api/v1/dependencies response (non-secret diagnostics only)."""

    service: str = _SERVICE_NAME
    simulated: bool
    dependencies: list[Any] = Field(default_factory=list)
    settings: dict[str, Any] = Field(default_factory=dict)


def _new_correlation_id() -> str:
    return f"corr_{uuid.uuid4().hex[:20]}"


def _correlation_of(request: Request) -> str:
    state_value = getattr(request.state, "correlation_id", None)
    if isinstance(state_value, str) and state_value:
        return state_value
    from_context = CORRELATION_ID.get()
    if from_context:
        return from_context
    return _new_correlation_id()


def _error_json(
    request: Request, *, status_code: int, code: ErrorCode, message: str, stage: str | None = None, retryable: bool = False, details: dict[str, Any] | None = None
) -> JSONResponse:
    correlation_id = _correlation_of(request)
    error = TrustMemoryError(
        message,
        code=code,
        http_status=status_code,
        retryable=retryable,
        stage=stage,
        details=details,
    )
    payload = to_error_response(error, correlation_id=correlation_id).model_dump(mode="json")
    response = JSONResponse(status_code=status_code, content=payload)
    response.headers["X-Correlation-ID"] = correlation_id
    return response


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(TrustMemoryError)
    async def _trustmemory_error(request: Request, exc: TrustMemoryError) -> JSONResponse:
        correlation_id = _correlation_of(request)
        payload = to_error_response(exc, correlation_id=correlation_id).model_dump(mode="json")
        response = JSONResponse(status_code=exc.http_status, content=payload)
        response.headers["X-Correlation-ID"] = correlation_id
        return response

    @app.exception_handler(RequestValidationError)
    async def _request_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        parts: list[str] = []
        for item in exc.errors()[:8]:
            raw_loc = item.get("loc", ())
            loc = ".".join(str(part) for part in raw_loc if part not in ("body", "query", "path")) or "request"
            msg = str(item.get("msg", "invalid value")).split("\n")[0]
            # Never echo raw input values: they may contain untrusted or sensitive data.
            parts.append(f"{loc[:64]}: {msg[:160]}")
        message = ("Request validation failed: " + "; ".join(parts))[:1900]
        return _error_json(
            request,
            status_code=422,
            code=ErrorCode.VALIDATION_ERROR,
            message=message,
            stage="REQUEST_VALIDATION",
            details={"error_count": len(exc.errors())},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        status_code = int(exc.status_code)
        if status_code == 404:
            message = "Endpoint not found."
        elif status_code == 405:
            message = "Method not allowed for this endpoint."
        else:
            message = f"HTTP {status_code} request rejected."
        return _error_json(
            request,
            status_code=status_code,
            code=ErrorCode.INVALID_REQUEST,
            message=message,
            stage="HTTP",
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "unhandled_exception",
            extra={"extra_fields": {"exception_type": type(exc).__name__, "validation_fields": ([{"field": ".".join(map(str, e["loc"])), "type": e["type"]} for e in exc.errors()[:8]] if isinstance(exc, ValidationError) else [])}},
        )
        return _error_json(
            request,
            status_code=500,
            code=ErrorCode.INTERNAL_ERROR,
            message="Unexpected internal server error.",
            stage="INTERNAL",
            details={"validation_fields": [{"field": ".".join(map(str, e["loc"])), "type": e["type"]} for e in exc.errors()[:8]]} if isinstance(exc, ValidationError) and request.app.state.settings.app_env == "development" else None,
        )


def create_app(
    settings: Settings | None = None,
    *,
    container: DependencyContainer | None = None,
    configure_logs: bool = True,
) -> FastAPI:
    """Create the FastAPI application with a fully wired dependency container."""
    settings = settings or get_settings()
    if container is None:
        if settings.dependency_mode == "live":
            from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
            from backend.app.memory.api.services import MemoryServices
            from backend.app.verification.service import RealVerifier

            services = MemoryServices.from_env(settings)
            container = build_container(
                settings, memory=LiveMemoryAdapter(services),
                verifier=RealVerifier(policy_version=settings.verification_policy_version),
            )
        else:
            container = build_container(settings)
    if configure_logs:
        configure_logging(settings.log_level)

    app = FastAPI(
        title="TrustMemory Member 1 - Agent Orchestration",
        description=(
            "Specialist agents, three-mode orchestration, provider abstraction and "
            "FAKE/LIVE dependency boundaries. FAKE dependencies are labelled simulated."
        ),
        version="1.0.0",
    )
    app.state.settings = settings
    app.state.container = container
    if container.lineage_store is not None:
        app.state.lineage_store = container.lineage_store
    if settings.dependency_mode == "live":
        from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
        if isinstance(container.memory, LiveMemoryAdapter):
            app.state.memory_services = container.memory.services

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Correlation-ID", "Authorization", "X-API-Key"],
        expose_headers=["X-Correlation-ID"],
    )

    register_exception_handlers(app)

    @app.middleware("http")
    async def correlation_middleware(request: Request, call_next):
        supplied = request.headers.get("X-Correlation-ID", "")
        correlation_id = supplied if _CORRELATION_PATTERN.match(supplied or "") else _new_correlation_id()
        request.state.correlation_id = correlation_id
        token = CORRELATION_ID.set(correlation_id)
        started = time.monotonic()
        status_code = 500
        try:
            try:
                response = await call_next(request)
                status_code = response.status_code
            except Exception as exc:  # last-resort envelope; handlers normally cover this
                logger.error(
                    "unhandled_exception",
                    extra={"extra_fields": {"exception_type": type(exc).__name__, "validation_fields": ([{"field": ".".join(map(str, e["loc"])), "type": e["type"]} for e in exc.errors()[:8]] if isinstance(exc, ValidationError) else [])}},
                )
                response = _error_json(
                    request,
                    status_code=500,
                    code=ErrorCode.INTERNAL_ERROR,
                    message="Unexpected internal server error.",
                    stage="INTERNAL",
                    details={"validation_fields": [{"field": ".".join(map(str, e["loc"])), "type": e["type"]} for e in exc.errors()[:8]]} if isinstance(exc, ValidationError) and settings.app_env == "development" else None,
                )
                status_code = response.status_code
            response.headers["X-Correlation-ID"] = correlation_id
            return response
        finally:
            duration_ms = round((time.monotonic() - started) * 1000.0, 2)
            logger.info(
                "http_request",
                extra={
                    "extra_fields": {
                        "method": request.method[:8],
                        "path": request.url.path[:160],
                        "status_code": status_code,
                        "duration_ms": duration_ms,
                    }
                },
            )
            CORRELATION_ID.reset(token)

    app.include_router(agents.router, prefix="/api/v1")
    app.include_router(tasks.router, prefix="/api/v1")
    app.include_router(modes.router, prefix="/api/v1")
    app.include_router(verification.router)
    app.include_router(demo.router)
    app.include_router(providers.router)
    app.include_router(evaluation.router, prefix="/api/v1")
    app.include_router(transfer.router, prefix="/api/v1")
    app.include_router(memory_router, prefix="/api/v1")  # Member 2 collective memory

    def _health() -> HealthResponse:
        current: DependencyContainer = app.state.container
        descriptors = current.dependencies()
        provider_desc = current.provider.describe()
        return HealthResponse(
            app_env=current.settings.app_env,
            provider=provider_desc.implementation,
            provider_mode=provider_desc.mode,
            simulated_dependencies=any(item.mode is ProviderMode.FAKE for item in descriptors),
            verification_policy_version=current.settings.verification_policy_version,
        )

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, str]:
        return {
            "service": _SERVICE_NAME,
            "docs": "/docs",
            "health": "/health",
            "dependencies": "/api/v1/dependencies",
            "api": "/api/v1",
        }

    @app.get("/health", response_model=HealthResponse, tags=["diagnostics"], summary="Liveness and provider mode")
    def health() -> HealthResponse:
        return _health()

    @app.get("/api/v1/health", response_model=HealthResponse, tags=["diagnostics"], summary="Liveness and provider mode")
    def api_health() -> HealthResponse:
        return _health()

    @app.get(
        "/api/v1/dependencies",
        response_model=DependenciesResponse,
        tags=["diagnostics"],
        summary="List wired dependency adapters and their FAKE/LIVE labels",
    )
    def dependencies() -> DependenciesResponse:
        current: DependencyContainer = app.state.container
        descriptors = current.dependencies()
        return DependenciesResponse(
            simulated=any(item.mode is ProviderMode.FAKE for item in descriptors),
            dependencies=descriptors,
            settings=current.settings.public_diagnostics(),
        )

    return app


app = create_app()


__all__ = [
    "DependenciesResponse",
    "HealthResponse",
    "app",
    "create_app",
    "register_exception_handlers",
]
