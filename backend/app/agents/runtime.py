"""Bounded specialist agent runtime: reasoning -> validation -> execution -> interpretation.

Security and authority invariants enforced here:
- The system prompt is runtime-authored only; untrusted task/lesson/tool data goes into
  ``ProviderRequest.user_payload`` solely as data.
- Model output is parsed into strict typed response models; one controlled repair retry.
- Only typed, allow-listed ``ActionSpec`` values can reach ``ActionExecutorPort``.
- Actions are checked against agent permissions, the task's verified fixture/engine and
  duplicate-action rules before execution.
- Tool loops are hard-bounded to at most 3 tool steps.
- An agent-reported outcome is recorded separately and is never independent verification.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from backend.app.contracts.actions import (
    ActionSpec,
    ToolExecutionResult,
    action_key,
)
from backend.app.contracts.agents import (
    AgentProfile,
    AgentRun,
    MemoryUsageSummary,
    ModelMetadata,
)
from backend.app.contracts.base import AGENT_TOOL_STEP_HARD_LIMIT, StrictModel, utc_now
from backend.app.contracts.enums import (
    AgentReportedOutcome,
    AgentRole,
    AgentRunStatus,
    AgentStage,
    ExecutionMode,
    MemoryUsageStatus,
    ProviderMode,
    ProviderPurpose,
    ScopeMatchLevel,
    StructuredOutputSchema,
    ToolExecutionStatus,
    TraceEventType,
)
from backend.app.contracts.errors import AgentExecutionFailure, ErrorCode
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.providers import ProviderRequest, ProviderResponse
from backend.app.contracts.retrieval import StarterPack
from backend.app.contracts.tasks import TaskContext
from backend.app.contracts.verification import GammaReview
from backend.app.core.config import Settings
from backend.app.core.errors import (
    ActionNotPermittedError,
    ActionRejectedError,
    InvalidModelOutputError,
    RunTimeoutError,
    TrustMemoryError,
)
from backend.app.ports.action_executor_port import ActionExecutorPort
from backend.app.ports.base import PortError
from backend.app.ports.provider_port import ProviderPort
from backend.app.providers.base import redact_diagnostic
from backend.app.providers.exceptions import ProviderCallError
from backend.app.providers.prompts import REPAIR_INSTRUCTIONS
from .execution_context import ModelCallState
from .prompts import (
    build_extraction_system_prompt,
    build_runbook_review_system_prompt,
    build_system_prompt,
)
from .registry import AgentRegistry
from .response_parser import parse_structured_output
from .safety import safe_identifier, validate_action_targets_task
from .trace_builder import ExecutionTraceBuilder


@dataclass
class _Failure(Exception):
    code: Any
    status: AgentRunStatus
    stage: AgentStage
    message: str
    retryable: bool = False
    trace_sequence_number: int | None = None

    def to_failure(self) -> AgentExecutionFailure:
        return AgentExecutionFailure(
            code=self.code,
            stage=self.stage.value,
            message=self.message[:2000],
            retryable=self.retryable,
            trace_sequence_number=self.trace_sequence_number,
        )


@dataclass
class RuntimeOutcome:
    """Result of a reasoning run plus its applied lesson candidate (if any)."""

    run: AgentRun
    applied_lesson: Any | None = None
    notes: list[str] = field(default_factory=list)


def _first_table(task: TaskContext) -> str:
    return task.table_ids[0]


class AgentRuntime:
    """Executes Alpha/Beta tool-using runs and Gamma advisory runbook reviews."""

    def __init__(
        self,
        *,
        provider: ProviderPort,
        registry: AgentRegistry,
        action_executor: ActionExecutorPort,
        settings: Settings,
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.action_executor = action_executor
        self.settings = settings

    # ------------------------------------------------------------------ helpers
    def _provider_context(self, state: ModelCallState) -> tuple[str, str, ProviderMode, str]:
        descriptor = self.provider.describe()
        if state.provider:
            return (
                state.provider,
                state.model_id or "unknown",
                state.provider_mode or descriptor.mode,
                state.adapter or descriptor.implementation,
            )
        return (descriptor.implementation, "unknown", descriptor.mode, descriptor.implementation)

    def _model_metadata(self, profile: AgentProfile, state: ModelCallState) -> ModelMetadata:
        provider, model_id, provider_mode, adapter = self._provider_context(state)
        return ModelMetadata(
            provider=provider[:240],
            model_id=model_id[:240],
            provider_mode=provider_mode,
            adapter=adapter[:240],
            prompt_version=profile.prompt_version,
            temperature=self.settings.llm_temperature,
            request_ids=state.request_ids[:20],
            total_model_calls=min(state.total_model_calls, 12),
            repair_attempts=min(state.repair_attempts, 1),
            latency_ms=round(max(state.latency_ms, 0.0), 3),
        )

    def _call_structured(
        self,
        *,
        profile: AgentProfile,
        run_id: str,
        idempotency_key: str,
        purpose: ProviderPurpose,
        schema: StructuredOutputSchema,
        system_prompt: str,
        base_payload: dict[str, Any],
        timeout_seconds: float,
        state: ModelCallState,
        trace: ExecutionTraceBuilder,
    ) -> StrictModel:
        """Call the provider with at most one controlled repair retry.

        Raises ``_Failure`` on transport failure or schema validation failure.
        """
        payload: dict[str, Any] = dict(base_payload)
        max_attempts = max(0, min(self.settings.agent_output_validation_repair_attempts, 1)) + 1
        last_rejected_trace: int | None = None
        for attempt_index in range(max_attempts):
            payload["repair_attempt"] = attempt_index
            if attempt_index > 0:
                payload["repair_instructions"] = REPAIR_INSTRUCTIONS
                payload["validation_errors"] = errors_text
            state.request_counter += 1
            request_id = safe_identifier(f"{run_id}_p{state.request_counter}_", schema.value[:24])
            try:
                request = ProviderRequest(
                    request_id=request_id,
                    agent_id=profile.agent_id,
                    purpose=purpose,
                    provider_profile=profile.provider_profile,
                    expected_schema=schema,
                    system_prompt=system_prompt,
                    user_payload=payload,
                    temperature=self.settings.llm_temperature,
                    timeout_seconds=max(1.0, min(timeout_seconds, 120.0)),
                    max_retries=max(0, min(self.settings.llm_max_retries, 4)),
                    idempotency_key=f"{idempotency_key}:p{state.request_counter}"[:160],
                )
            except ValueError as exc:
                # Bounded payload enforcement: never send an oversized or malformed payload.
                event = trace.add(
                    AgentStage.PROMPT_BUILD,
                    TraceEventType.MODEL_RESPONSE_REJECTED,
                    {"request_id": request_id, "reason": "provider_request_rejected"},
                )
                raise _Failure(
                    code=ErrorCode.INTERNAL_ERROR,
                    status=AgentRunStatus.FAILED,
                    stage=AgentStage.PROMPT_BUILD,
                    message=f"Provider request could not be built safely: {str(exc)[:300]}",
                    retryable=False,
                    trace_sequence_number=event.sequence_number,
                ) from None
            state.record_request_id(request_id)
            state.total_model_calls += 1
            started = time.monotonic()
            trace.add(
                AgentStage.MODEL_REASONING,
                TraceEventType.MODEL_REQUESTED,
                {
                    "request_id": request_id,
                    "purpose": purpose.value,
                    "expected_schema": schema.value,
                    "repair_attempt": attempt_index,
                },
            )
            try:
                response: ProviderResponse = self.provider.generate_structured(request)
            except ProviderCallError as exc:
                state.latency_ms += (time.monotonic() - started) * 1000.0
                state.provider = state.provider or exc.provider
                state.model_id = state.model_id or exc.model_id
                descriptor = self.provider.describe()
                state.provider_mode = state.provider_mode or descriptor.mode
                state.adapter = state.adapter or descriptor.implementation
                event = trace.add(
                    AgentStage.MODEL_REASONING,
                    TraceEventType.MODEL_RESPONSE_REJECTED,
                    {
                        "request_id": request_id,
                        "error_code": exc.code.value,
                        "attempts": min(int(exc.attempts), 5),
                        "reason": "provider_call_failed",
                        "http_status": exc.http_status,
                        "diagnostic_reference": (exc.diagnostic_reference or "")[:300] or None,
                    },
                )
                last_rejected_trace = event.sequence_number
                status = (
                    AgentRunStatus.TIMEOUT
                    if exc.code.value == "PROVIDER_TIMEOUT"
                    else AgentRunStatus.FAILED
                )
                raise _Failure(
                    code=exc.code,
                    status=status,
                    stage=AgentStage.MODEL_REASONING,
                    message=f"Provider call failed: {exc.code.value} (HTTP {exc.http_status}).",
                    retryable=exc.retryable,
                    trace_sequence_number=event.sequence_number,
                ) from None
            except Exception as exc:  # defensive: unknown provider failure
                state.latency_ms += (time.monotonic() - started) * 1000.0
                event = trace.add(
                    AgentStage.MODEL_REASONING,
                    TraceEventType.MODEL_RESPONSE_REJECTED,
                    {"request_id": request_id, "reason": "provider_unexpected_error"},
                )
                raise _Failure(
                    code=InvalidModelOutputError.default_code,
                    status=AgentRunStatus.FAILED,
                    stage=AgentStage.MODEL_REASONING,
                    message=f"Provider failed unexpectedly ({type(exc).__name__}).",
                    trace_sequence_number=event.sequence_number,
                ) from None

            state.latency_ms += max(0.0, float(response.latency_ms))
            state.provider = response.provider
            state.model_id = response.model_id
            state.provider_mode = response.provider_mode
            state.adapter = response.adapter
            trace.add(
                AgentStage.MODEL_REASONING,
                TraceEventType.MODEL_RESPONSE_RECEIVED,
                {
                    "request_id": request_id,
                    "provider_mode": response.provider_mode.value,
                    "provider": response.provider[:64],
                    "model_id": response.model_id[:64],
                    "has_output": response.output is not None,
                },
            )
            parsed = parse_structured_output(
                schema,
                output=response.output,
                parse_error=response.parse_error,
                diagnostic_reference=response.diagnostic_reference,
            )
            if parsed.model is not None:
                return parsed.model

            errors_text = "; ".join(parsed.errors[:3])[:300]
            event = trace.add(
                AgentStage.MODEL_REASONING,
                TraceEventType.MODEL_RESPONSE_REJECTED,
                {
                    "request_id": request_id,
                    "reason": "schema_validation_failed",
                    "errors": errors_text,
                    "diagnostic_reference": (parsed.diagnostic_reference or "")[:300] or None,
                },
            )
            last_rejected_trace = event.sequence_number
            if attempt_index + 1 < max_attempts:
                state.repair_attempts = min(state.repair_attempts + 1, 1)
                continue
            raise _Failure(
                code=InvalidModelOutputError.default_code,
                status=AgentRunStatus.FAILED,
                stage=AgentStage.MODEL_REASONING,
                message=(
                    f"Model output failed strict validation for {schema.value} "
                    f"(repair rejected): {errors_text[:400]}"
                ),
                retryable=False,
                trace_sequence_number=last_rejected_trace,
            )
        raise _Failure(  # pragma: no cover - loop always returns/raises
            code=InvalidModelOutputError.default_code,
            status=AgentRunStatus.FAILED,
            stage=AgentStage.MODEL_REASONING,
            message="Model output failed strict validation.",
        )

    @staticmethod
    def _retrieved_entries(starter_pack: StarterPack | None, policy: Any) -> list[dict[str, Any]]:
        if starter_pack is None:
            return []
        max_items = max(0, int(getattr(policy, "max_retrieved_lessons", 3)))
        entries: list[dict[str, Any]] = []
        for result in starter_pack.lessons[:max_items]:
            draft = result.lesson_draft
            scope = draft.scope
            entries.append(
                {
                    "lesson": {
                        "lesson_id": result.lesson.lesson_id,
                        "version": result.lesson.version,
                        "title": result.lesson.title,
                        "lifecycle_status": result.lesson.lifecycle_status.value,
                        "scope_match": result.lesson.scope_match.value,
                        "verification_id": result.lesson.verification_id,
                    },
                    "lesson_draft": {
                        "title": draft.title,
                        "description": draft.description[:800],
                        "fault_type": draft.fault_type.value,
                        "scope": {
                            "database_engine": scope.database_engine.value,
                            "minimum_database_version": scope.minimum_database_version,
                            "maximum_database_version": scope.maximum_database_version,
                            "fault_type": scope.fault_type.value,
                            "workload_profile": scope.workload_profile.value,
                            "query_pattern": scope.query_pattern[:240],
                            "table_size_band": scope.table_size_band.value,
                            "required_conditions": list(scope.required_conditions)[:6],
                            "avoid_conditions": list(scope.avoid_conditions)[:6],
                        },
                        "preconditions": list(draft.preconditions)[:6],
                        "avoid_when": list(draft.avoid_when)[:6],
                        "action": draft.action.model_dump(mode="json"),
                        "expected_effects": list(draft.expected_effects)[:6],
                        "claims": [
                            {
                                "claim_id": claim.claim_id,
                                "statement": claim.statement[:400],
                                "claim_type": claim.claim_type.value,
                                "criticality": claim.criticality.value,
                            }
                            for claim in draft.claims[:8]
                        ],
                    },
                    "rank": result.rank,
                    "scope_match_explanation": result.scope_match_explanation[:400],
                    "limitations": list(result.limitations)[:4],
                    "verification_reference": result.verification_reference,
                }
            )
        return entries

    @staticmethod
    def _compatible_candidates(starter_pack: StarterPack | None) -> list[Any]:
        if starter_pack is None:
            return []
        eligible = []
        for result in starter_pack.lessons:
            if (
                result.lesson.scope_match is ScopeMatchLevel.COMPATIBLE
                and result.lesson.lifecycle_status.value in ("VERIFIED", "CONDITIONAL")
            ):
                eligible.append(result)
        return eligible

    @staticmethod
    def _memory_usage(
        starter_pack: StarterPack | None,
        *,
        applied_result: Any | None,
        any_retrieved: bool,
    ) -> MemoryUsageSummary:
        if starter_pack is None:
            return MemoryUsageSummary()
        common = {
            "memory_mode": starter_pack.memory_mode,
            "is_simulated": starter_pack.is_simulated,
            "starter_pack_id": starter_pack.pack_id,
            "retrieved_count": min(len(starter_pack.lessons), 10),
        }
        if not starter_pack.lessons:
            return MemoryUsageSummary(status=MemoryUsageStatus.EMPTY, **common)
        if applied_result is not None:
            return MemoryUsageSummary(
                status=MemoryUsageStatus.APPLIED,
                applied_lesson_id=applied_result.lesson.lesson_id,
                applied_lesson_version=applied_result.lesson.version,
                **common,
            )
        return MemoryUsageSummary(status=MemoryUsageStatus.RETRIEVED_NOT_APPLIED, **common)

    def _execute_action(
        self,
        *,
        profile: AgentProfile,
        task: TaskContext,
        action: ActionSpec,
        run_id: str,
        idempotency_key: str,
        step_index: int,
        timeout_seconds: float,
        trace: ExecutionTraceBuilder,
    ) -> ToolExecutionResult:
        """Validate permission + target, then execute via the approved executor."""
        try:
            self.registry.validate_agent_permissions(profile.agent_id, action.action_id)
        except ActionNotPermittedError as exc:
            event = trace.add(
                AgentStage.ACTION_VALIDATION,
                TraceEventType.ACTION_REJECTED,
                {"action_id": action.action_id.value, "reason": "permission_denied"},
            )
            raise _Failure(
                code=exc.code,
                status=AgentRunStatus.FAILED,
                stage=AgentStage.ACTION_VALIDATION,
                message=str(exc)[:1000],
                trace_sequence_number=event.sequence_number,
            ) from None

        try:
            validate_action_targets_task(action, task)
        except ActionRejectedError as exc:
            event = trace.add(
                AgentStage.ACTION_VALIDATION,
                TraceEventType.ACTION_REJECTED,
                {"action_id": action.action_id.value, "reason": "target_mismatch"},
            )
            raise _Failure(
                code=exc.code,
                status=AgentRunStatus.FAILED,
                stage=AgentStage.ACTION_VALIDATION,
                message=str(exc)[:1000],
                trace_sequence_number=event.sequence_number,
            ) from None

        trace.add(
            AgentStage.ACTION_VALIDATION,
            TraceEventType.ACTION_VALIDATED,
            {
                "action_id": action.action_id.value,
                "fixture_id": action.fixture_id,
                "step": step_index,
            },
        )
        trace.add(
            AgentStage.ACTION_EXECUTION,
            TraceEventType.ACTION_EXECUTION_REQUESTED,
            {"action_id": action.action_id.value, "step": step_index},
        )
        try:
            result = self.action_executor.execute_action(
                task,
                action,
                run_id,
                f"{idempotency_key}:a{step_index}"[:160],
            )
        except PortError as exc:
            event = trace.add(
                AgentStage.ACTION_EXECUTION,
                TraceEventType.ACTION_EXECUTION_FAILED,
                {
                    "action_id": action.action_id.value,
                    "step": step_index,
                    "error_code": exc.code.value,
                },
            )
            raise _Failure(
                code=exc.code,
                status=AgentRunStatus.FAILED,
                stage=AgentStage.ACTION_EXECUTION,
                message=f"Action execution failed: {exc.message}"[:1000],
                retryable=exc.retryable,
                trace_sequence_number=event.sequence_number,
            ) from None
        if len(result.summary) > 240:
            result = result.model_copy(update={"summary": result.summary[:240]})
        if result.status is ToolExecutionStatus.COMPLETED:
            trace.add(
                AgentStage.ACTION_EXECUTION,
                TraceEventType.ACTION_EXECUTION_COMPLETED,
                {
                    "action_id": action.action_id.value,
                    "step": step_index,
                    "simulated": result.simulated,
                    "status": result.status.value,
                },
            )
        else:
            trace.add(
                AgentStage.ACTION_EXECUTION,
                TraceEventType.ACTION_EXECUTION_FAILED,
                {
                    "action_id": action.action_id.value,
                    "step": step_index,
                    "status": result.status.value,
                    "error_code": result.error_code or "UNKNOWN",
                },
            )
        return result

    def _build_run(
        self,
        *,
        profile: AgentProfile,
        task: TaskContext,
        run_id: str,
        mode: ExecutionMode,
        idempotency_key: str,
        started_at: Any,
        started_monotonic: float,
        status: AgentRunStatus,
        stage: AgentStage,
        trace: ExecutionTraceBuilder,
        state: ModelCallState,
        memory_used: MemoryUsageSummary,
        retrieved_refs: list[Any],
        action_requests: list[ActionSpec],
        tool_results: list[ToolExecutionResult],
        agent_reported_outcome: AgentReportedOutcome,
        execution_summary: str | None,
        failure: AgentExecutionFailure | None,
    ) -> AgentRun:
        completed_at = utc_now()
        if completed_at < started_at:
            completed_at = started_at
        duration_ms = max(0.0, (time.monotonic() - started_monotonic) * 1000.0)
        return AgentRun(
            run_id=run_id,
            task_id=task.task_id,
            agent_id=profile.agent_id,
            status=status,
            mode=mode,
            stage=stage,
            prompt_version=profile.prompt_version,
            idempotency_key=idempotency_key[:128],
            memory_used=memory_used,
            retrieved_lesson_refs=retrieved_refs[:10],
            action_requests=action_requests[:AGENT_TOOL_STEP_HARD_LIMIT],
            tool_results=tool_results[:AGENT_TOOL_STEP_HARD_LIMIT],
            trace_events=trace.events(),
            agent_reported_outcome=agent_reported_outcome,
            model_metadata=self._model_metadata(profile, state),
            execution_summary=(execution_summary or None),
            failure=failure,
            started_at=started_at,
            completed_at=completed_at,
            total_duration_ms=round(duration_ms, 3),
        )

    # ------------------------------------------------------------- public: run
    def run(
        self,
        profile: AgentProfile,
        task: TaskContext,
        *,
        mode: ExecutionMode,
        run_id: str,
        correlation_id: str,
        idempotency_key: str,
        starter_pack: StarterPack | None = None,
        max_tool_steps: int | None = None,
        timeout_seconds: float | None = None,
    ) -> RuntimeOutcome:
        """Run a reasoning agent (Alpha or Beta) against one task."""
        if profile.role is AgentRole.RUNBOOK_ADVERSARIAL_REVIEW:
            raise ActionNotPermittedError(
                "Agent Gamma has no permitted actions and can only perform runbook review."
            )
        started_at = utc_now()
        started_monotonic = time.monotonic()
        trace = ExecutionTraceBuilder(
            run_id=run_id,
            agent_id=profile.agent_id,
            task_id=task.task_id,
            correlation_id=correlation_id,
        )
        state = ModelCallState()

        declared_max = min(
            profile.maximum_tool_steps,
            self.settings.agent_max_tool_steps,
            AGENT_TOOL_STEP_HARD_LIMIT,
            int(max_tool_steps) if max_tool_steps is not None else AGENT_TOOL_STEP_HARD_LIMIT,
        )
        max_steps = max(0, declared_max)
        effective_timeout = max(
            1.0,
            min(
                float(timeout_seconds) if timeout_seconds is not None else profile.timeout_seconds,
                profile.timeout_seconds,
                self.settings.agent_timeout_seconds if self.settings.agent_timeout_seconds > 0 else 3600.0,
            ),
        )

        action_requests: list[ActionSpec] = []
        tool_results: list[ToolExecutionResult] = []
        retrieved_refs = [item.lesson for item in (starter_pack.lessons if starter_pack else [])]
        applied_result: Any | None = None
        agent_reported_outcome = AgentReportedOutcome.UNKNOWN
        memory_used = self._memory_usage(
            starter_pack, applied_result=None, any_retrieved=bool(starter_pack and starter_pack.lessons)
        )
        execution_summary: str | None = None

        trace.add(
            AgentStage.RECEIVED,
            TraceEventType.RUN_RECEIVED,
            {"mode": mode.value, "agent_role": profile.role.value},
        )

        def fail(exc: _Failure, *, memory_override: MemoryUsageSummary | None = None) -> RuntimeOutcome:
            event = trace.add(
                AgentStage.FAILED,
                TraceEventType.RUN_FAILED,
                {"error_code": exc.code.value, "stage": exc.stage.value, "status": exc.status.value},
            )
            exc.trace_sequence_number = exc.trace_sequence_number or event.sequence_number
            run = self._build_run(
                profile=profile,
                task=task,
                run_id=run_id,
                mode=mode,
                idempotency_key=idempotency_key,
                started_at=started_at,
                started_monotonic=started_monotonic,
                status=exc.status,
                stage=AgentStage.FAILED,
                trace=trace,
                state=state,
                memory_used=memory_override or memory_used,
                retrieved_refs=retrieved_refs,
                action_requests=action_requests,
                tool_results=tool_results,
                agent_reported_outcome=agent_reported_outcome,
                execution_summary=execution_summary,
                failure=exc.to_failure(),
            )
            return RuntimeOutcome(run=run, applied_lesson=None, notes=[exc.message])

        try:
            trace.add(
                AgentStage.CONTEXT_VALIDATION,
                TraceEventType.CONTEXT_VALIDATED,
                {
                    "fault_type": task.fault_type.value,
                    "database_engine": task.database_engine.value,
                    "fixture_id": task.fixture_id,
                },
            )
            if starter_pack is not None:
                trace.add(
                    AgentStage.MEMORY_RETRIEVAL,
                    TraceEventType.STARTER_PACK_LOADED,
                    {
                        "pack_id": starter_pack.pack_id,
                        "lesson_count": min(len(starter_pack.lessons), 10),
                        "memory_mode": starter_pack.memory_mode.value,
                    },
                )
                if not starter_pack.lessons:
                    trace.add(
                        AgentStage.MEMORY_RETRIEVAL,
                        TraceEventType.NO_MEMORY_AVAILABLE,
                        {"reason": "starter_pack_empty"},
                    )

            base_user_payload: dict[str, Any] = {
                "task_context": task.model_dump(mode="json"),
                "retrieved_lessons": self._retrieved_entries(starter_pack, profile.memory_policy),
                "memory_policy": profile.memory_policy.model_dump(mode="json"),
            }

            trace.add(
                AgentStage.PROMPT_BUILD,
                TraceEventType.AGENT_PROMPT_BUILT,
                {
                    "prompt_version": profile.prompt_version,
                    "purpose": ProviderPurpose.AGENT_REASONING.value,
                },
            )
            reasoning = self._call_structured(
                profile=profile,
                run_id=run_id,
                idempotency_key=idempotency_key,
                purpose=ProviderPurpose.AGENT_REASONING,
                schema=StructuredOutputSchema.AGENT_REASONING_RESPONSE,
                system_prompt=build_system_prompt(profile),
                base_payload=base_user_payload,
                timeout_seconds=effective_timeout,
                state=state,
                trace=trace,
            )
            proposed_action = getattr(reasoning, "proposed_action", None)
            abstain = bool(getattr(reasoning, "abstain", False))

            if abstain or proposed_action is None:
                agent_reported_outcome = AgentReportedOutcome.ABSTAINED
                memory_used = self._memory_usage(
                    starter_pack,
                    applied_result=None,
                    any_retrieved=bool(starter_pack and starter_pack.lessons),
                )
                summary_text = str(getattr(reasoning, "reasoning_summary", "Agent abstained."))
                execution_summary = (
                    f"Agent {profile.name} did not execute an action: {summary_text[:600]}"
                )[:2000]
                trace.add(
                    AgentStage.COMPLETED,
                    TraceEventType.RUN_COMPLETED,
                    {
                        "agent_reported_outcome": agent_reported_outcome.value,
                        "tool_steps": 0,
                    },
                )
                run = self._build_run(
                    profile=profile,
                    task=task,
                    run_id=run_id,
                    mode=mode,
                    idempotency_key=idempotency_key,
                    started_at=started_at,
                    started_monotonic=started_monotonic,
                    status=AgentRunStatus.COMPLETED,
                    stage=AgentStage.COMPLETED,
                    trace=trace,
                    state=state,
                    memory_used=memory_used,
                    retrieved_refs=retrieved_refs,
                    action_requests=[],
                    tool_results=[],
                    agent_reported_outcome=agent_reported_outcome,
                    execution_summary=execution_summary,
                    failure=None,
                )
                return RuntimeOutcome(run=run, applied_lesson=None, notes=["agent_abstained"])

            # ------------------------------------------------------ action loop
            executed_keys: set[str] = set()
            executed_steps = 0
            pending_action: ActionSpec | None = proposed_action
            first_action = True
            interpretation = None
            while pending_action is not None:
                if time.monotonic() - started_monotonic > effective_timeout:
                    raise _Failure(
                        code=RunTimeoutError.default_code,
                        status=AgentRunStatus.TIMEOUT,
                        stage=AgentStage.ACTION_VALIDATION,
                        message="Agent run exceeded its configured timeout before executing the next action.",
                        retryable=True,
                    )
                if executed_steps >= max_steps:
                    if first_action:
                        raise _Failure(
                            code=ActionRejectedError.default_code,
                            status=AgentRunStatus.FAILED,
                            stage=AgentStage.ACTION_VALIDATION,
                            message="No tool steps are available for this agent.",
                        )
                    event = trace.add(
                        AgentStage.ACTION_VALIDATION,
                        TraceEventType.ACTION_REJECTED,
                        {"action_id": pending_action.action_id.value, "reason": "max_tool_steps"},
                    )
                    notes = ["follow-up action ignored: maximum tool steps reached"]
                    pending_action = None
                    break

                trace.add(
                    AgentStage.ACTION_VALIDATION,
                    TraceEventType.ACTION_PROPOSED,
                    {
                        "action_id": pending_action.action_id.value,
                        "step": executed_steps + 1,
                    },
                )
                key = action_key(pending_action)
                if key in executed_keys:
                    event = trace.add(
                        AgentStage.ACTION_VALIDATION,
                        TraceEventType.ACTION_REJECTED,
                        {"action_id": pending_action.action_id.value, "reason": "duplicate_action"},
                    )
                    if first_action:
                        raise _Failure(
                            code=ErrorCode.DUPLICATE_ACTION_BLOCKED,
                            status=AgentRunStatus.FAILED,
                            stage=AgentStage.ACTION_VALIDATION,
                            message="Duplicate identical action blocked before execution.",
                            trace_sequence_number=event.sequence_number,
                        )
                    pending_action = None
                    break

                # Detect the compatible retrieved lesson whose action is being applied.
                if applied_result is None:
                    for candidate in self._compatible_candidates(starter_pack):
                        if action_key(candidate.lesson_draft.action) == key:
                            applied_result = candidate
                            break

                result = self._execute_action(
                    profile=profile,
                    task=task,
                    action=pending_action,
                    run_id=run_id,
                    idempotency_key=idempotency_key,
                    step_index=executed_steps + 1,
                    timeout_seconds=effective_timeout,
                    trace=trace,
                )
                executed_keys.add(key)
                executed_steps += 1
                action_requests.append(pending_action)
                tool_results.append(result)

                memory_used = self._memory_usage(
                    starter_pack,
                    applied_result=applied_result,
                    any_retrieved=bool(starter_pack and starter_pack.lessons),
                )

                # Interpret the actual tool results.
                interpret_payload: dict[str, Any] = {
                    "task_context": task.model_dump(mode="json"),
                    "tool_results": [item.model_dump(mode="json") for item in tool_results],
                    "action_requests": [item.model_dump(mode="json") for item in action_requests],
                    "retrieved_lessons": self._retrieved_entries(starter_pack, profile.memory_policy),
                }
                trace.add(
                    AgentStage.PROMPT_BUILD,
                    TraceEventType.AGENT_PROMPT_BUILT,
                    {
                        "prompt_version": profile.prompt_version,
                        "purpose": ProviderPurpose.RESULT_INTERPRETATION.value,
                    },
                )
                interpretation = self._call_structured(
                    profile=profile,
                    run_id=run_id,
                    idempotency_key=idempotency_key,
                    purpose=ProviderPurpose.RESULT_INTERPRETATION,
                    schema=StructuredOutputSchema.RESULT_INTERPRETATION_RESPONSE,
                    system_prompt=build_system_prompt(profile),
                    base_payload=interpret_payload,
                    timeout_seconds=effective_timeout,
                    state=state,
                    trace=trace,
                )
                agent_reported_outcome = interpretation.observed_outcome
                pending_action = interpretation.follow_up_action
                first_action = False
                if pending_action is not None and executed_steps >= max_steps:
                    trace.add(
                        AgentStage.ACTION_VALIDATION,
                        TraceEventType.ACTION_REJECTED,
                        {"action_id": pending_action.action_id.value, "reason": "max_tool_steps"},
                    )
                    pending_action = None
                    break

            if time.monotonic() - started_monotonic > effective_timeout:
                raise _Failure(
                    code=RunTimeoutError.default_code,
                    status=AgentRunStatus.TIMEOUT,
                    stage=AgentStage.COMPLETED,
                    message="Agent run exceeded its configured timeout.",
                    retryable=True,
                )

            memory_used = self._memory_usage(
                starter_pack,
                applied_result=applied_result,
                any_retrieved=bool(starter_pack and starter_pack.lessons),
            )
            action_names = ", ".join(item.action_id.value for item in tool_results)
            if tool_results:
                ok = all(item.status is ToolExecutionStatus.COMPLETED for item in tool_results)
                execution_summary = (
                    f"Proposed and executed {action_names} through the approved executor "
                    f"(all_completed={ok}); agent reports {agent_reported_outcome.value} "
                    "based on actual tool results. Agent-reported outcome is not independent verification."
                )[:2000]
            else:
                execution_summary = (
                    f"Agent {profile.name} reported {agent_reported_outcome.value} without executing an action."
                )[:2000]

            trace.add(
                AgentStage.COMPLETED,
                TraceEventType.RUN_COMPLETED,
                {
                    "agent_reported_outcome": agent_reported_outcome.value,
                    "tool_steps": executed_steps,
                    "memory_usage": memory_used.status.value,
                },
            )
            run = self._build_run(
                profile=profile,
                task=task,
                run_id=run_id,
                mode=mode,
                idempotency_key=idempotency_key,
                started_at=started_at,
                started_monotonic=started_monotonic,
                status=AgentRunStatus.COMPLETED,
                stage=AgentStage.COMPLETED,
                trace=trace,
                state=state,
                memory_used=memory_used,
                retrieved_refs=retrieved_refs,
                action_requests=action_requests,
                tool_results=tool_results,
                agent_reported_outcome=agent_reported_outcome,
                execution_summary=execution_summary,
                failure=None,
            )
            notes: list[str] = []
            if applied_result is not None:
                notes.append(
                    f"Applied compatible lesson {applied_result.lesson.lesson_id} v{applied_result.lesson.version} from starter pack."
                )
            return RuntimeOutcome(run=run, applied_lesson=applied_result, notes=notes)
        except _Failure as exc:
            return fail(exc)
        except TrustMemoryError as exc:
            wrapped = _Failure(
                code=exc.code,
                status=AgentRunStatus.FAILED,
                stage=AgentStage.FAILED,
                message=exc.message[:1000],
                retryable=exc.retryable,
            )
            return fail(wrapped)

    # --------------------------------------------------- public: gamma review
    def run_runbook_review(
        self,
        profile: AgentProfile,
        task: TaskContext,
        *,
        runbook: Any,
        lesson: LessonDraft | LessonRecord | None,
        mode: ExecutionMode,
        run_id: str,
        correlation_id: str,
        idempotency_key: str,
        timeout_seconds: float | None = None,
    ) -> tuple[AgentRun, GammaReview | None]:
        """Run Gamma's advisory runbook review. Gamma executes no actions and has no tools."""
        started_at = utc_now()
        started_monotonic = time.monotonic()
        trace = ExecutionTraceBuilder(
            run_id=run_id,
            agent_id=profile.agent_id,
            task_id=task.task_id,
            correlation_id=correlation_id,
        )
        state = ModelCallState()
        trace.add(
            AgentStage.RECEIVED,
            TraceEventType.RUN_RECEIVED,
            {"mode": mode.value, "agent_role": profile.role.value},
        )
        trace.add(
            AgentStage.CONTEXT_VALIDATION,
            TraceEventType.CONTEXT_VALIDATED,
            {
                "fault_type": task.fault_type.value,
                "database_engine": task.database_engine.value,
                "fixture_id": task.fixture_id,
                "has_lesson": lesson is not None,
            },
        )

        effective_timeout = max(
            1.0,
            min(
                float(timeout_seconds) if timeout_seconds is not None else profile.timeout_seconds,
                profile.timeout_seconds,
                self.settings.agent_timeout_seconds if self.settings.agent_timeout_seconds > 0 else 3600.0,
            ),
        )
        draft_payload: dict[str, Any] | None = None
        if isinstance(lesson, LessonDraft):
            draft_payload = lesson.model_dump(mode="json")
        elif isinstance(lesson, LessonRecord):
            draft_payload = lesson.draft.model_dump(mode="json")
        payload: dict[str, Any] = {
            "task_context": task.model_dump(mode="json"),
            "runbook": runbook.model_dump(mode="json"),
            "lesson_draft": draft_payload,
            "advisory_only": True,
            "permitted_actions": [],
        }
        try:
            trace.add(
                AgentStage.PROMPT_BUILD,
                TraceEventType.AGENT_PROMPT_BUILT,
                {
                    "prompt_version": profile.prompt_version,
                    "purpose": ProviderPurpose.RUNBOOK_REVIEW.value,
                },
            )
            review = self._call_structured(
                profile=profile,
                run_id=run_id,
                idempotency_key=idempotency_key,
                purpose=ProviderPurpose.RUNBOOK_REVIEW,
                schema=StructuredOutputSchema.RUNBOOK_REVIEW_RESPONSE,
                system_prompt=build_runbook_review_system_prompt(profile),
                base_payload=payload,
                timeout_seconds=effective_timeout,
                state=state,
                trace=trace,
            )
            assert isinstance(review, GammaReview)
            if lesson is not None:
                draft = lesson.draft if isinstance(lesson, LessonRecord) else lesson
                known_claims = {claim.claim_id for claim in draft.claims}
                for review_item in review.comparisons:
                    if review_item.claim_id is not None and review_item.claim_id not in known_claims:
                        raise _Failure(
                            code=InvalidModelOutputError.default_code,
                            status=AgentRunStatus.FAILED,
                            stage=AgentStage.MODEL_REASONING,
                            message="Runbook review referenced a claim_id that is not in the candidate lesson.",
                        )
            had_negative = any(
                item.comparison.value in ("CONTRADICTED", "INSUFFICIENT_EVIDENCE")
                for item in review.comparisons
            )
            outcome = (
                AgentReportedOutcome.PARTIAL if had_negative else AgentReportedOutcome.SUCCESS
            )
            trace.add(
                AgentStage.COMPLETED,
                TraceEventType.TRACE_RECORDED,
                {
                    "comparisons": min(len(review.comparisons), 12),
                    "advisory_only": True,
                },
            )
            trace.add(
                AgentStage.COMPLETED,
                TraceEventType.RUN_COMPLETED,
                {
                    "agent_reported_outcome": outcome.value,
                    "tool_steps": 0,
                },
            )
            run = self._build_run(
                profile=profile,
                task=task,
                run_id=run_id,
                mode=mode,
                idempotency_key=idempotency_key,
                started_at=started_at,
                started_monotonic=started_monotonic,
                status=AgentRunStatus.COMPLETED,
                stage=AgentStage.COMPLETED,
                trace=trace,
                state=state,
                memory_used=MemoryUsageSummary(),
                retrieved_refs=[],
                action_requests=[],
                tool_results=[],
                agent_reported_outcome=outcome,
                execution_summary=(
                    "Gamma produced an advisory runbook review with no action execution."
                ),
                failure=None,
            )
            return run, review
        except _Failure as exc:
            event = trace.add(
                AgentStage.FAILED,
                TraceEventType.RUN_FAILED,
                {"error_code": exc.code.value, "stage": exc.stage.value, "status": exc.status.value},
            )
            exc.trace_sequence_number = exc.trace_sequence_number or event.sequence_number
            run = self._build_run(
                profile=profile,
                task=task,
                run_id=run_id,
                mode=mode,
                idempotency_key=idempotency_key,
                started_at=started_at,
                started_monotonic=started_monotonic,
                status=exc.status,
                stage=AgentStage.FAILED,
                trace=trace,
                state=state,
                memory_used=MemoryUsageSummary(),
                retrieved_refs=[],
                action_requests=[],
                tool_results=[],
                agent_reported_outcome=AgentReportedOutcome.UNKNOWN,
                execution_summary=None,
                failure=exc.to_failure(),
            )
            return run, None

    # --------------------------------------------------- public: extraction
    def extract_text(
        self,
        profile: AgentProfile,
        task: TaskContext,
        *,
        source_text: str,
        source_kind: str,
        run_id: str,
        correlation_id: str,
        idempotency_key: str,
        fake_scenario: str | None = None,
    ) -> tuple[StrictModel | None, ModelCallState, AgentExecutionFailure | None]:
        """Call the provider ExtractionResponse for unstructured lesson/trace text.

        Returns (parsed ExtractionResponse or None, call state, failure or None).
        """
        trace = ExecutionTraceBuilder(
            run_id=run_id,
            agent_id=profile.agent_id,
            task_id=task.task_id,
            correlation_id=correlation_id,
        )
        state = ModelCallState()
        payload: dict[str, Any] = {
            "task_context": task.model_dump(mode="json"),
            "source_kind": source_kind,
            "source_text": source_text[:12000],
        }
        if fake_scenario:
            payload["fake_scenario"] = fake_scenario
        try:
            parsed = self._call_structured(
                profile=profile,
                run_id=run_id,
                idempotency_key=idempotency_key,
                purpose=ProviderPurpose.TEXT_EXTRACTION,
                schema=StructuredOutputSchema.EXTRACTION_RESPONSE,
                system_prompt=build_extraction_system_prompt(profile),
                base_payload=payload,
                timeout_seconds=self.settings.agent_timeout_seconds,
                state=state,
                trace=trace,
            )
            return parsed, state, None
        except _Failure as exc:
            return None, state, exc.to_failure()


__all__ = ["AgentRuntime", "ModelCallState", "RuntimeOutcome"]
