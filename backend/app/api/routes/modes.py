"""Three-mode orchestration endpoints (Mode 1, Mode 2, Mode 3).

Pipeline domain outcomes (agent failures, unverifiable drafts, dependency outage)
are returned as HTTP 200 with ``ModeResult.status`` carrying FAILED,
DEPENDENCY_UNAVAILABLE or NEEDS_REVIEW and ``failure`` populated. Only request
validation errors and registry/permission errors use non-2xx envelopes.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from backend.app.api.dependencies import authorize_live_run, get_container, mode_service_for
from backend.app.api.rate_limit import enforce_live_mode_rate_limit
from backend.app.contracts.modes import (
    Mode1Request,
    Mode2Request,
    Mode3Request,
    ModeResult,
)
from backend.app.orchestration.dependency_container import DependencyContainer

router = APIRouter(prefix="/modes", tags=["modes"])


@router.post(
    "/verify-lesson",
    response_model=ModeResult,
    summary="Mode 1: verify a supplied lesson draft, text or external trace",
)
def verify_lesson(
    request: Mode1Request, http_request: Request, container: DependencyContainer = Depends(get_container)
) -> ModeResult:
    principal_id = authorize_live_run(http_request)
    if principal_id:
        enforce_live_mode_rate_limit(http_request, principal_id)
    return mode_service_for(container, request.provider_route).verify_lesson(request)


@router.post(
    "/solve-and-verify",
    response_model=ModeResult,
    summary="Mode 2: run a specialist agent (Alpha/Beta) and verify its candidate lesson",
)
def solve_and_verify(
    request: Mode2Request, http_request: Request, container: DependencyContainer = Depends(get_container)
) -> ModeResult:
    principal_id = authorize_live_run(http_request, request.agent_id)
    if principal_id:
        enforce_live_mode_rate_limit(http_request, principal_id)
    return mode_service_for(container, request.provider_route).solve_and_verify(request)


@router.post(
    "/runbook-verify",
    response_model=ModeResult,
    summary="Mode 3: Gamma advisory runbook review plus runbook-backed verification",
)
def runbook_verify(
    request: Mode3Request, http_request: Request, container: DependencyContainer = Depends(get_container)
) -> ModeResult:
    principal_id = authorize_live_run(http_request)
    if principal_id:
        enforce_live_mode_rate_limit(http_request, principal_id)
    return mode_service_for(container, request.provider_route).runbook_verify(request)


__all__ = ["router"]
