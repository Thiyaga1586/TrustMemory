"""Task execution endpoints: ``POST /tasks/run`` and ``GET /tasks/{run_id}``.

A run executes Mode 2 (solve-and-verify) for the requested agent. Pipeline outcomes
(with their own failure codes) are returned inside the ``ModeResult`` envelope with
HTTP 200; request validation, unknown/disabled agents and role violations remain HTTP
errors with the standard ``ErrorResponse`` envelope.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request

from backend.app.api.dependencies import authorize_live_run, get_container
from backend.app.api.rate_limit import enforce_live_mode_rate_limit
from backend.app.agents.safety import safe_identifier
from backend.app.contracts.agents import AgentProfile, AgentRun, ModelMetadata
from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import (
    AgentReportedOutcome,
    AgentRunStatus,
    AgentStage,
    ExecutionMode,
    ProviderMode,
)
from backend.app.contracts.errors import AgentExecutionFailure, ErrorCode
from backend.app.contracts.modes import Mode2Request, ModeResult, RunRequest, RunResponse
from backend.app.core.errors import AgentNotFoundError, ValidationProblem
from backend.app.orchestration.dependency_container import DependencyContainer

router = APIRouter(prefix="/tasks", tags=["tasks"])


def _synthetic_failed_run(
    result: ModeResult, *, container: DependencyContainer, profile: AgentProfile | None
) -> AgentRun:
    """Build the AgentRun record for a Mode 2 request that failed before reasoning."""
    settings = container.settings
    provider_desc = container.provider.describe()
    run_id = result.run_id or safe_identifier("run_", uuid.uuid4().hex[:20])
    prompt_version = profile.prompt_version if profile is not None else "unknown-v1"
    failure = result.failure or AgentExecutionFailure(
        code=ErrorCode.INTERNAL_ERROR,
        stage="ORCHESTRATION",
        message="The task run ended before an agent execution record was produced.",
    )
    status = (
        AgentRunStatus.TIMEOUT
        if failure.code in (ErrorCode.PROVIDER_TIMEOUT, ErrorCode.RUN_TIMEOUT)
        else AgentRunStatus.FAILED
    )
    started_at = result.created_at
    completed_at = utc_now()
    if completed_at < started_at:
        completed_at = started_at
    return AgentRun(
        run_id=run_id,
        task_id=result.task_id,
        agent_id=result.agent_id,
        status=status,
        mode=result.mode,
        stage=AgentStage.FAILED,
        prompt_version=prompt_version,
        idempotency_key=result.idempotency_key,
        trace_events=[],
        agent_reported_outcome=AgentReportedOutcome.UNKNOWN,
        model_metadata=ModelMetadata(
            provider=provider_desc.implementation[:64],
            model_id=(
                settings.llm_model if settings.llm_provider != "fake" and settings.llm_model else "fake-deterministic-v1"
            )[:64],
            provider_mode=provider_desc.mode,
            adapter=provider_desc.implementation[:64],
            prompt_version=prompt_version,
            temperature=settings.llm_temperature,
            request_ids=[],
            total_model_calls=0,
            repair_attempts=0,
            latency_ms=0.0,
        ),
        execution_summary=None,
        failure=failure,
        started_at=started_at,
        completed_at=completed_at,
        total_duration_ms=0.0,
    )


def build_run_response(result: ModeResult, *, container: DependencyContainer) -> RunResponse:
    """Assemble the public ``RunResponse`` from a Mode 2 ``ModeResult``."""
    profile: AgentProfile | None
    try:
        profile = container.registry.get(result.agent_id)
    except AgentNotFoundError:  # pragma: no cover - defensive
        profile = None
    agent_run = result.agent_run
    if agent_run is None:
        agent_run = _synthetic_failed_run(result, container=container, profile=profile)
    return RunResponse(
        request_id=result.request_id,
        correlation_id=result.correlation_id,
        run_id=agent_run.run_id,
        task_id=result.task_id,
        agent_id=result.agent_id,
        mode=result.mode,
        status=agent_run.status,
        agent_reported_outcome=agent_run.agent_reported_outcome,
        verification_status=result.lifecycle_status,
        run=agent_run,
        mode_result=result,
        created_at=result.created_at,
    )


@router.post("/run", response_model=RunResponse, summary="Run one agent task through Mode 2")
def run_task(
    request: RunRequest, http_request: Request, container: DependencyContainer = Depends(get_container)
) -> RunResponse:
    principal_id = authorize_live_run(http_request, request.agent_id)
    if principal_id:
        enforce_live_mode_rate_limit(http_request, principal_id)
    if request.mode is not ExecutionMode.MODE_2_SOLVE_AND_VERIFY:
        raise ValidationProblem(
            "POST /api/v1/tasks/run supports only MODE_2_SOLVE_AND_VERIFY. Use "
            "/api/v1/modes/verify-lesson or /api/v1/modes/runbook-verify for the other modes.",
            details={"mode": request.mode.value},
        )
    mode2_request = Mode2Request(
        request_id=request.request_id,
        task=request.task,
        agent_id=request.agent_id,
        execution_policy=request.execution_policy,
        idempotency_key=request.idempotency_key,
    )
    result = container.mode_service.solve_and_verify(mode2_request)
    response = build_run_response(result, container=container)
    return container.run_manager.save(response)


@router.get("/{run_id}", response_model=RunResponse, summary="Fetch a previously created run")
def get_run(run_id: str, http_request: Request, container: DependencyContainer = Depends(get_container)) -> RunResponse:
    if container.settings.dependency_mode == "live":
        from backend.app.memory.api.security import get_principal
        get_principal(http_request)
    result = container.run_manager.get(run_id)
    authorize_live_run(http_request, result.agent_id)
    return result


__all__ = ["build_run_response", "router"]
