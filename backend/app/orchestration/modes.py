"""Mode 1 (verify lesson), Mode 2 (solve and verify) and Mode 3 (runbook verify).

All three modes use the shared ``SharedVerificationPipeline`` for candidate publication,
independent verification and lifecycle application. Only collective memory applies
lifecycle status; agents and Gamma reviews are advisory.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from pydantic import ValidationError

from backend.app.agents.extractor import ExperienceExtractor, make_provenance
from backend.app.agents.registry import AgentRegistry
from backend.app.agents.runtime import AgentRuntime
from backend.app.agents.safety import safe_identifier, stable_key, validate_action_targets_task
from backend.app.contracts.agents import AgentProfile
from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import (
    AgentReportedOutcome,
    AgentRole,
    AgentRunStatus,
    ExecutionMode,
    LessonLifecycleStatus,
    ModeResultStatus,
    OutcomeType,
    ProviderMode,
    SourceType,
    ToolExecutionStatus,
)
from backend.app.contracts.errors import ErrorCode
from backend.app.contracts.experiences import EnvironmentScope, ExperienceRecord
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.modes import (
    ExecutionPolicy,
    ExternalTraceInput,
    ExternalTracePayload,
    Mode1Request,
    Mode2Request,
    Mode3Request,
    ModeResult,
)
from backend.app.contracts.retrieval import (
    OutcomeFeedback,
    StarterPack,
    task_context_hash,
)
from backend.app.contracts.tasks import TaskContext
from backend.app.core.config import Settings
from backend.app.core.errors import (
    ActionRejectedError,
    AgentRoleNotAllowedError,
    ExtractionError,
    MemoryDependencyUnavailableError,
    TrustMemoryError,
    ValidationProblem,
    VerificationDependencyUnavailableError,
    VerificationFailedError,
    failure_from_error,
)
from backend.app.ports.base import (
    DependencyDescriptor,
    PortError,
    PortTimeoutError,
    PortUnavailableError,
)
from backend.app.ports.memory_port import MemoryPort
from backend.app.ports.provider_port import ProviderPort
from backend.app.ports.verifier_port import VerifierPort
from backend.app.providers.response_models import ExtractionResponse
from . import policies
from .pipeline import PipelineAbort, SharedVerificationPipeline, VerificationOutcome
from .result_builder import build_mode_result
from .state_machine import OrchestrationState, OrchestrationStateMachine


def _new_request_ids(request: Any, mode: ExecutionMode) -> tuple[str, str, str]:
    request_id = request.request_id or safe_identifier("req_", uuid.uuid4().hex[:20])
    correlation_id = safe_identifier("corr_", uuid.uuid4().hex[:20])
    if request.idempotency_key:
        idempotency_key = request.idempotency_key[:128]
    else:
        idempotency_key = stable_key("idem", mode.value, request_id)
    return request_id, correlation_id, idempotency_key


class ModeService:
    """Implements the three execution modes using shared orchestration components."""

    def __init__(
        self,
        *,
        settings: Settings,
        registry: AgentRegistry,
        provider: ProviderPort,
        memory: MemoryPort,
        verifier: VerifierPort,
        runtime: AgentRuntime,
        extractor: ExperienceExtractor,
        pipeline: SharedVerificationPipeline,
        lineage_store: Any | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.provider = provider
        self.memory = memory
        self.verifier = verifier
        self.runtime = runtime
        self.extractor = extractor
        self.pipeline = pipeline
        self.lineage_store = lineage_store

    # ------------------------------------------------------------- descriptors
    def _provider_desc(self) -> DependencyDescriptor:
        return self.provider.describe()

    def _memory_desc(self) -> DependencyDescriptor:
        return self.memory.describe()

    def _verifier_desc(self) -> DependencyDescriptor:
        return self.verifier.describe()

    def _executor_desc(self) -> DependencyDescriptor:
        executor = getattr(self.verifier, "action_executor", None)
        if executor is not None and hasattr(executor, "describe"):
            return executor.describe()
        return self.verifier.describe()

    @staticmethod
    def _stage_for_error(error: TrustMemoryError) -> str:
        """Best-effort pipeline stage label for a failure envelope."""
        if error.stage:
            return error.stage
        code = error.code
        if code is ErrorCode.EXTRACTION_ERROR:
            return "EXTRACTION"
        if code is ErrorCode.ACTION_REJECTED:
            return "ACTION_VALIDATION"
        if code in (
            ErrorCode.VERIFICATION_FAILED,
            ErrorCode.RUNBOOK_VERIFICATION_FAILED,
            ErrorCode.VERIFICATION_SCOPE_MISMATCH,
        ):
            return "VERIFICATION"
        if code in (
            ErrorCode.VERIFICATION_DEPENDENCY_UNAVAILABLE,
            ErrorCode.MEMORY_DEPENDENCY_UNAVAILABLE,
        ):
            return "DEPENDENCY"
        if code is ErrorCode.CANDIDATE_PUBLICATION_FAILED:
            return "CANDIDATE_PUBLICATION"
        return "ORCHESTRATION"

    # ------------------------------------------------------------ result helpers
    def _abort_result(
        self,
        *,
        mode: ExecutionMode,
        state: OrchestrationStateMachine,
        abort: PipelineAbort,
        request_id: str,
        correlation_id: str,
        task_id: str,
        agent_id: str,
        idempotency_key: str,
        input_format: str,
        input_excerpt: str,
        used: list[DependencyDescriptor],
        limitations: list[str],
        run_id: str | None = None,
        extracted_lesson: LessonDraft | None = None,
        experience: Any | None = None,
        candidate: LessonRecord | None = None,
        agent_run: Any | None = None,
        applied_lesson: Any | None = None,
        outcome_feedback: OutcomeFeedback | None = None,
        runbook: Any | None = None,
        runbook_comparisons: Any | None = None,
        gamma_review: Any | None = None,
    ) -> ModeResult:
        final_candidate = abort.candidate if abort.candidate is not None else candidate
        combined_limitations = list(limitations) + list(abort.limitations)
        return build_mode_result(
            mode=mode,
            request_id=request_id,
            correlation_id=correlation_id,
            task_id=task_id,
            agent_id=agent_id,
            idempotency_key=idempotency_key,
            status=abort.status,
            run_id=run_id,
            input_format=input_format,
            input_excerpt=input_excerpt,
            extracted_lesson=extracted_lesson,
            experience=experience,
            candidate=final_candidate,
            verification_report=abort.report,
            verification_requested=abort.verification_requested,
            verification_applied=False,
            lifecycle_status=(
                final_candidate.lifecycle_status if final_candidate is not None else None
            ),
            runbook=runbook,
            runbook_comparisons=abort.runbook_comparisons or runbook_comparisons,
            gamma_review=gamma_review,
            agent_run=agent_run,
            memory_usage=(agent_run.memory_used if agent_run is not None else None),
            applied_lesson=applied_lesson,
            outcome_feedback=outcome_feedback,
            state_history=state.history(),
            used_dependencies=used,
            limitations=combined_limitations,
            failure=failure_from_error(
                abort.error, stage=abort.error.stage or "ORCHESTRATION"
            ),
        )

    @staticmethod
    def _pipeline_status_for_error(error: TrustMemoryError, *, default: ModeResultStatus) -> ModeResultStatus:
        if error.code in (
            ErrorCode.MEMORY_DEPENDENCY_UNAVAILABLE,
            ErrorCode.VERIFICATION_DEPENDENCY_UNAVAILABLE,
            ErrorCode.PROVIDER_UNAVAILABLE,
        ):
            return ModeResultStatus.DEPENDENCY_UNAVAILABLE
        return default

    # ================================================================== MODE 1
    def verify_lesson(self, request: Mode1Request) -> ModeResult:
        """Mode 1: verify a supplied lesson draft, text or external trace."""
        mode = ExecutionMode.MODE_1_VERIFY_LESSON
        request_id, correlation_id, idempotency_key = _new_request_ids(request, mode)
        task = request.task_context
        agent_id = request.source_agent_id or "agent_alpha"
        state = OrchestrationStateMachine(mode=mode.value)
        state.transition(OrchestrationState.CONTEXT_VALIDATED, reason="mode1 request validated")
        used: list[DependencyDescriptor] = []
        limitations: list[str] = []
        if request.lesson_draft is not None:
            input_format = "LESSON_DRAFT"
            input_excerpt = f"{request.lesson_draft.title}: {request.lesson_draft.description}"
        elif request.lesson_text is not None:
            input_format = "LESSON_TEXT"
            input_excerpt = request.lesson_text
        else:
            input_format = "EXTERNAL_TRACE"
            input_excerpt = request.external_trace.content if request.external_trace is not None else ""
        draft: LessonDraft | None = None

        try:
            draft, _, _, extraction_notes = self._resolve_mode1_draft(
                request,
                task=task,
                request_id=request_id,
                correlation_id=correlation_id,
                idempotency_key=idempotency_key,
                state=state,
                used=used,
            )
            limitations.extend(extraction_notes)
        except PipelineAbort as abort:
            return self._abort_result(
                mode=mode,
                state=state,
                abort=abort,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=agent_id,
                idempotency_key=idempotency_key,
                input_format=input_format,
                input_excerpt=input_excerpt,
                used=used,
                limitations=limitations,
                runbook=request.runbook,
            )

        assert draft is not None
        mode1_run_id = safe_identifier("mode1_", request_id)
        exp_provenance = make_provenance(
            task=task,
            source_agent_id=agent_id,
            source_run_id=mode1_run_id,
            source_type=draft.provenance.source_type,
            source_reference=draft.provenance.source_reference,
            prompt_version=draft.provenance.prompt_version,
            provider=draft.provenance.provider,
            model_id=draft.provenance.model_id,
            execution_trace_reference=draft.provenance.execution_trace_reference,
        )
        experience = ExperienceRecord(
            experience_id=safe_identifier("exp_", f"mode1_{request_id}"),
            agent_id=agent_id,
            run_id=mode1_run_id,
            task_id=task.task_id,
            summary=f"Structured/extracted lesson input ({input_format}) for {task.fault_type.value}: {draft.title}"[:1000],
            observations=[f"Input format: {input_format}; claims={len(draft.claims)}; action={draft.action.action_id.value}."],
            failed_attempts=[],
            successful_steps=[],
            environment_scope=EnvironmentScope(
                database_engine=task.database_engine,
                database_version=task.database_version,
                workload_profile=task.workload_profile,
                fixture_id=task.fixture_id,
                query_template_id=task.query_template_id,
                table_ids=list(task.table_ids),
                row_count_band=task.row_count_band,
                constraints=list(task.constraints),
            ),
            provenance=exp_provenance,
            created_at=utc_now(),
        )
        used.append(self._memory_desc())
        try:
            self.memory.record_experience(experience)
        except PortUnavailableError as exc:
            state.transition(
                OrchestrationState.DEPENDENCY_UNAVAILABLE,
                reason="memory_unavailable_recording_experience",
            )
            return self._abort_result(
                mode=mode,
                state=state,
                abort=PipelineAbort(
                    status=ModeResultStatus.DEPENDENCY_UNAVAILABLE,
                    error=MemoryDependencyUnavailableError(
                        f"Memory dependency unavailable while recording private experience: {exc.message}"[:1000],
                        retryable=True,
                    ),
                ),
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=agent_id,
                idempotency_key=idempotency_key,
                input_format=input_format,
                input_excerpt=input_excerpt,
                used=used,
                limitations=limitations,
                extracted_lesson=draft,
                experience=experience,
                runbook=request.runbook,
            )
        except Exception as exc:
            state.transition(OrchestrationState.FAILED, reason="experience_record_failed")
            return self._abort_result(
                mode=mode,
                state=state,
                abort=PipelineAbort(
                    status=ModeResultStatus.FAILED,
                    error=MemoryDependencyUnavailableError(
                        f"Private experience could not be recorded: {str(exc)[:400]}",
                        retryable=False,
                    ),
                ),
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=agent_id,
                idempotency_key=idempotency_key,
                input_format=input_format,
                input_excerpt=input_excerpt,
                used=used,
                limitations=limitations,
                extracted_lesson=draft,
                experience=experience,
                runbook=request.runbook,
            )

        candidate_idem = stable_key("cand", mode.value, idempotency_key)
        try:
            candidate = self.pipeline.publish_candidate(state, draft, candidate_idem)
        except PipelineAbort as abort:
            # Publish may fail before or after transitioning; report lists used deps honestly.
            return self._abort_result(
                mode=mode,
                state=state,
                abort=abort,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=agent_id,
                idempotency_key=idempotency_key,
                input_format=input_format,
                input_excerpt=input_excerpt,
                used=used,
                limitations=limitations,
                extracted_lesson=draft,
                experience=experience,
                runbook=request.runbook,
            )

        used.append(self._verifier_desc())
        try:
            verified: VerificationOutcome = self.pipeline.verify_and_apply(state, task, candidate)
        except PipelineAbort as abort:
            return self._abort_result(
                mode=mode,
                state=state,
                abort=abort,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=agent_id,
                idempotency_key=idempotency_key,
                input_format=input_format,
                input_excerpt=input_excerpt,
                used=used,
                limitations=limitations,
                extracted_lesson=draft,
                experience=experience,
                candidate=candidate,
                runbook=request.runbook,
            )

        runbook_comparisons = []
        if request.runbook is not None:
            try:
                rb = self.verifier.verify_with_runbook(task, verified.candidate, request.runbook)
                if self.settings.is_production and (
                    rb.verifier_mode is ProviderMode.FAKE or rb.is_simulated
                ):
                    limitations.append(
                        "Supplementary simulated runbook comparison was refused in production mode."
                    )
                elif rb.lesson_id == verified.candidate.lesson_id and rb.lesson_version == verified.candidate.version:
                    runbook_comparisons = list(rb.comparisons)
                    for note in rb.limitations:
                        if note not in limitations:
                            limitations.append(note)
                else:
                    limitations.append(
                        "Supplementary runbook comparison was not bound to the candidate version and was ignored."
                    )
            except Exception as exc:  # supplementary only: primary verification already applied
                limitations.append(
                    f"Supplementary runbook comparison could not be completed ({type(exc).__name__}); primary verification result is unchanged."
                )

        return build_mode_result(
            mode=mode,
            request_id=request_id,
            correlation_id=correlation_id,
            task_id=task.task_id,
            agent_id=agent_id,
            idempotency_key=idempotency_key,
            status=verified.status,
            input_format=input_format,
            input_excerpt=input_excerpt,
            extracted_lesson=draft,
            experience=experience,
            candidate=verified.candidate,
            verification_report=verified.report,
            verification_requested=True,
            verification_applied=True,
            lifecycle_status=verified.lifecycle_status,
            runbook=request.runbook,
            runbook_comparisons=runbook_comparisons,
            state_history=state.history(),
            used_dependencies=used,
            limitations=list(limitations) + list(verified.limitations),
        )

    # --------------------------------------------------------- Mode 1 internals
    def _parse_json_object_strict(self, text: str, *, label: str) -> dict[str, Any]:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            raise ExtractionError(f"{label} looked like structured JSON but was malformed and was rejected.") from None
        if not isinstance(parsed, dict):
            raise ExtractionError(f"{label} must be a JSON object.")
        return parsed

    def _draft_from_json_object(
        self,
        obj: dict[str, Any],
        *,
        profile: AgentProfile,
        task: TaskContext,
        source_type: SourceType,
        source_reference: str,
        source_agent_id: str,
    ) -> tuple[LessonDraft, list[str]]:
        try:
            return LessonDraft.model_validate(obj), []
        except ValidationError:
            pass
        try:
            payload = ExternalTracePayload.model_validate(obj)
        except ValidationError:
            raise ExtractionError(
                "Structured JSON did not match the LessonDraft or ExternalTracePayload schema and was rejected."
            ) from None
        provenance = make_provenance(
            task=task,
            source_agent_id=source_agent_id,
            source_run_id=safe_identifier("extract_", source_reference),
            source_type=source_type,
            source_reference=source_reference,
            prompt_version=profile.prompt_version,
            provider="structured_input",
            model_id="none",
            execution_trace_reference=safe_identifier("trace_", source_reference),
        )
        draft = self.extractor.draft_from_external_trace_payload(payload, task=task, provenance=provenance)
        return draft, ["Lesson draft was constructed deterministically from a structured external trace payload."]

    def _extract_with_provider(
        self,
        *,
        profile: AgentProfile,
        task: TaskContext,
        source_text: str,
        source_kind: str,
        source_type: SourceType,
        source_reference: str,
        request_id: str,
        correlation_id: str,
        idempotency_key: str,
        state: OrchestrationStateMachine,
        used: list[DependencyDescriptor],
    ) -> tuple[LessonDraft, list[str]]:
        extract_run_id = safe_identifier("extract_", request_id)
        raw_scenario = task.task_metadata.get("fake_scenario")
        fake_scenario = str(raw_scenario) if isinstance(raw_scenario, str) and raw_scenario else None
        used.append(self._provider_desc())
        parsed, call_state, failure = self.runtime.extract_text(
            profile,
            task,
            source_text=source_text,
            source_kind=source_kind,
            run_id=extract_run_id,
            correlation_id=correlation_id,
            idempotency_key=stable_key("extract", idempotency_key, source_kind),
            fake_scenario=fake_scenario,
        )
        if failure is not None:
            error = TrustMemoryError(
                failure.message,
                code=failure.code,
                retryable=failure.retryable,
                stage=failure.stage,
            )
            abort_status = self._pipeline_status_for_error(error, default=ModeResultStatus.FAILED)
            state.transition(
                OrchestrationState.DEPENDENCY_UNAVAILABLE
                if abort_status is ModeResultStatus.DEPENDENCY_UNAVAILABLE
                else OrchestrationState.FAILED,
                reason="extraction provider failed",
            )
            raise PipelineAbort(status=abort_status, error=error)
        if not isinstance(parsed, ExtractionResponse):
            state.transition(OrchestrationState.FAILED, reason="extraction returned invalid response")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=ExtractionError("Extraction provider returned an unexpected response type."),
            )
        if parsed.abstain:
            state.transition(OrchestrationState.FAILED, reason="extraction abstained")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=ExtractionError(
                    "The extraction model declined to extract a reusable lesson from the supplied text."
                ),
            )
        provenance = make_provenance(
            task=task,
            source_agent_id=profile.agent_id,
            source_run_id=extract_run_id,
            source_type=source_type,
            source_reference=source_reference,
            prompt_version=profile.prompt_version,
            provider=call_state.provider or "unknown",
            model_id=call_state.model_id or "unknown",
            execution_trace_reference=safe_identifier("trace_", extract_run_id),
        )
        try:
            draft = self.extractor.draft_from_extraction_response(parsed, task=task, provenance=provenance)
        except ExtractionError as exc:
            state.transition(OrchestrationState.FAILED, reason="extraction invalid")
            raise PipelineAbort(status=ModeResultStatus.FAILED, error=exc) from None
        return draft, [
            "Lesson draft was extracted from untrusted text by the provider; it remains an untrusted draft until independent verification."
        ]

    def _resolve_mode1_draft(
        self,
        request: Mode1Request,
        *,
        task: TaskContext,
        request_id: str,
        correlation_id: str,
        idempotency_key: str,
        state: OrchestrationStateMachine,
        used: list[DependencyDescriptor],
    ) -> tuple[LessonDraft, str, str, list[str]]:
        profile = self.registry.get("agent_alpha")
        notes: list[str] = []
        if request.lesson_draft is not None:
            draft = request.lesson_draft
            input_format = "LESSON_DRAFT"
            excerpt = f"{draft.title}: {draft.description}"
        elif request.lesson_text is not None:
            text = request.lesson_text
            input_format = "LESSON_TEXT"
            excerpt = text
            stripped = text.strip()
            if stripped.startswith(("{", "[")):
                try:
                    obj = self._parse_json_object_strict(text, label="lesson_text")
                    draft, notes = self._draft_from_json_object(
                        obj,
                        profile=profile,
                        task=task,
                        source_type=SourceType.STRUCTURED_LESSON,
                        source_reference=f"lesson_text:{request_id}",
                        source_agent_id=request.source_agent_id or profile.agent_id,
                    )
                except ExtractionError as exc:
                    state.transition(OrchestrationState.FAILED, reason="lesson_text rejected")
                    raise PipelineAbort(status=ModeResultStatus.FAILED, error=exc) from None
            else:
                try:
                    draft, notes = self._extract_with_provider(
                        profile=profile,
                        task=task,
                        source_text=text,
                        source_kind="LESSON_TEXT",
                        source_type=SourceType.STRUCTURED_LESSON,
                        source_reference=f"lesson_text:{request_id}",
                        request_id=request_id,
                        correlation_id=correlation_id,
                        idempotency_key=idempotency_key,
                        state=state,
                        used=used,
                    )
                except ExtractionError as exc:  # pragma: no cover - handled in helper
                    state.transition(OrchestrationState.FAILED, reason="lesson_text rejected")
                    raise PipelineAbort(status=ModeResultStatus.FAILED, error=exc) from None
        else:
            trace = request.external_trace
            assert trace is not None
            input_format = "EXTERNAL_TRACE"
            excerpt = trace.content
            stripped = trace.content.strip()
            source_type = (
                SourceType.EXTERNAL_CONVERSATION
                if trace.source_kind == "CONVERSATION"
                else SourceType.EXTERNAL_EXECUTION_TRACE
            )
            source_reference = f"{trace.source_kind}:{trace.trace_id}"
            source_agent_id = request.source_agent_id or trace.source_agent_id or profile.agent_id
            if stripped.startswith(("{", "[")):
                try:
                    obj = self._parse_json_object_strict(trace.content, label="external_trace.content")
                    draft, notes = self._draft_from_json_object(
                        obj,
                        profile=profile,
                        task=task,
                        source_type=source_type,
                        source_reference=source_reference,
                        source_agent_id=source_agent_id,
                    )
                except ExtractionError as exc:
                    state.transition(OrchestrationState.FAILED, reason="external trace rejected")
                    raise PipelineAbort(status=ModeResultStatus.FAILED, error=exc) from None
            else:
                try:
                    draft, notes = self._extract_with_provider(
                        profile=profile,
                        task=task,
                        source_text=trace.content,
                        source_kind=trace.source_kind,
                        source_type=source_type,
                        source_reference=source_reference,
                        request_id=request_id,
                        correlation_id=correlation_id,
                        idempotency_key=idempotency_key,
                        state=state,
                        used=used,
                    )
                except ExtractionError as exc:  # pragma: no cover
                    state.transition(OrchestrationState.FAILED, reason="external trace rejected")
                    raise PipelineAbort(status=ModeResultStatus.FAILED, error=exc) from None

        # Shared draft safety checks: typed action must target the task fixture, and
        # the lesson scope must be compatible with the supplied task context.
        try:
            validate_action_targets_task(draft.action, task)
        except ActionRejectedError as exc:
            state.transition(OrchestrationState.FAILED, reason="action target rejected")
            raise PipelineAbort(status=ModeResultStatus.FAILED, error=exc) from None
        compatible, explanation = policies.lesson_scope_compatible(draft, task)
        if not compatible:
            state.transition(OrchestrationState.FAILED, reason="lesson scope incompatible with task")
            raise PipelineAbort(
                status=ModeResultStatus.FAILED,
                error=VerificationFailedError(
                    f"Lesson scope is not compatible with the supplied task context: {explanation}"[:1000],
                    code=ErrorCode.VERIFICATION_SCOPE_MISMATCH,
                ),
            )
        return draft, input_format, excerpt, notes

    # ================================================================== MODE 2
    def solve_and_verify(self, request: Mode2Request) -> ModeResult:
        """Mode 2: run a specialist agent through the full solve -> verify pipeline."""
        mode = ExecutionMode.MODE_2_SOLVE_AND_VERIFY
        request_id, correlation_id, idempotency_key = _new_request_ids(request, mode)
        task = request.task
        policy = request.execution_policy or ExecutionPolicy()
        profile = self.registry.get_for_execution(request.agent_id)
        if profile.role is AgentRole.RUNBOOK_ADVERSARIAL_REVIEW:
            raise AgentRoleNotAllowedError(
                "Agent Gamma is a review-only specialist with no permitted actions and cannot run Mode 2.",
                details={"agent_id": profile.agent_id},
            )
        state = OrchestrationStateMachine(mode=mode.value)
        state.transition(OrchestrationState.CONTEXT_VALIDATED, reason="mode2 request validated")
        run_id = safe_identifier("run_", uuid.uuid4().hex[:20])
        used: list[DependencyDescriptor] = []
        limitations: list[str] = []
        input_format = "AGENT_RUN"
        input_excerpt = task.description

        def early_failure(
            error: TrustMemoryError,
            *,
            status: ModeResultStatus = ModeResultStatus.FAILED,
            experience: Any | None = None,
            agent_run: Any | None = None,
            extracted_lesson: LessonDraft | None = None,
            candidate: LessonRecord | None = None,
            applied_lesson: Any | None = None,
            outcome_feedback: OutcomeFeedback | None = None,
        ) -> ModeResult:
            return build_mode_result(
                mode=mode,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=profile.agent_id,
                idempotency_key=idempotency_key,
                status=status,
                run_id=run_id,
                input_format=input_format,
                input_excerpt=input_excerpt,
                extracted_lesson=extracted_lesson,
                experience=experience,
                candidate=candidate,
                verification_requested=False,
                verification_applied=False,
                agent_run=agent_run,
                applied_lesson=applied_lesson,
                outcome_feedback=outcome_feedback,
                state_history=state.history(),
                used_dependencies=used,
                limitations=limitations,
                failure=failure_from_error(error, stage=error.stage or "ORCHESTRATION"),
            )

        # ------------------------------------------------------ memory starter pack
        starter_pack: StarterPack | None = None
        if profile.memory_policy.use_starter_pack:
            used.append(self._memory_desc())
            try:
                starter_pack = self.memory.build_starter_pack(profile.agent_id, task)
                if (
                    not isinstance(starter_pack, StarterPack)
                    or starter_pack.agent_id != profile.agent_id
                    or starter_pack.task_context_hash != task_context_hash(task)
                ):
                    raise ValueError("starter pack did not match the requesting agent/task context hash")
            except PortUnavailableError as exc:
                state.transition(
                    OrchestrationState.DEPENDENCY_UNAVAILABLE, reason="memory_unavailable_starter_pack"
                )
                return early_failure(
                    MemoryDependencyUnavailableError(
                        f"Memory dependency unavailable while building starter pack: {exc.message}"[:1000],
                        retryable=True,
                    ),
                    status=ModeResultStatus.DEPENDENCY_UNAVAILABLE,
                )
            except Exception as exc:
                state.transition(OrchestrationState.FAILED, reason="starter_pack_failed")
                return early_failure(
                    MemoryDependencyUnavailableError(
                        f"Starter pack could not be loaded safely: {str(exc)[:400]}",
                        retryable=False,
                    )
                )
            state.transition(
                OrchestrationState.STARTER_PACK_LOADED, reason="cold-start starter pack loaded"
            )

        # ----------------------------------- evidence-bounded transfer gate (fail-closed)
        gate_delivery_receipts: dict[tuple[str, int], str] = {}
        if starter_pack is not None and self.lineage_store is not None:
            from backend.app.transfer.candidates import authorize_starter_pack

            try:
                auth = authorize_starter_pack(
                    memory=self.memory,
                    verifier=self.verifier,
                    starter_pack=starter_pack,
                    task=task,
                    receiving_agent_id=profile.agent_id,
                    lineage_store=self.lineage_store,
                    run_probe=True,
                )
                starter_pack = auth.starter_pack
                gate_delivery_receipts = dict(auth.delivery_receipts)
                # Hard invariant: never pass an unauthorized shared lesson into AgentRuntime.
                if any(
                    (hit.lesson.lesson_id, hit.lesson.version) not in gate_delivery_receipts
                    for hit in starter_pack.lessons
                ):
                    starter_pack = starter_pack.model_copy(update={"lessons": []})
                    gate_delivery_receipts = {}
                    limitations.append("transfer_gate=FAIL_CLOSED:stripped_unauthorized_lesson")
                else:
                    limitations.append(
                        f"transfer_gate:candidates={auth.candidate_count}"
                        f",authorized={auth.authorized_count}"
                        f",blocked={auth.abstained_count}"
                        f",probes={auth.probe_count}"
                    )
                    for ev_note in auth.notes[:4]:
                        limitations.append(ev_note[:240])
            except Exception as exc:
                # Fail closed: an exception inside the gate strips all shared lessons.
                starter_pack = starter_pack.model_copy(update={"lessons": []})
                gate_delivery_receipts = {}
                limitations.append(f"transfer_gate=ERROR_FAIL_CLOSED:{type(exc).__name__}")

        # ---------------------------------------------------------- agent reasoning
        state.transition(OrchestrationState.AGENT_REASONING, reason="agent reasoning started")
        max_steps = max(
            0,
            min(
                profile.maximum_tool_steps,
                policy.max_tool_steps if policy.max_tool_steps is not None else 3,
                self.settings.agent_max_tool_steps,
                3,
            ),
        )
        configured_timeout = (
            self.settings.agent_timeout_seconds
            if self.settings.agent_timeout_seconds > 0
            else profile.timeout_seconds
        )
        timeout = max(
            1.0,
            min(
                profile.timeout_seconds,
                policy.timeout_seconds if policy.timeout_seconds is not None else profile.timeout_seconds,
                configured_timeout,
            ),
        )
        runtime_idem = stable_key("run", idempotency_key)
        used.append(self._provider_desc())
        outcome = self.runtime.run(
            profile,
            task,
            mode=mode,
            run_id=run_id,
            correlation_id=correlation_id,
            idempotency_key=runtime_idem,
            starter_pack=starter_pack,
            max_tool_steps=max_steps,
            timeout_seconds=timeout,
        )
        run = outcome.run
        if run.tool_results:
            used.append(self._executor_desc())
        limitations.extend(outcome.notes)

        applied_result = outcome.applied_lesson
        applied_lesson = applied_result.lesson if applied_result is not None else None

        if run.status is not AgentRunStatus.COMPLETED:
            failure = run.failure
            stage = failure.stage if failure is not None else "AGENT_RUN"
            error = TrustMemoryError(
                (failure.message if failure is not None else "Agent run did not complete."),
                code=(failure.code if failure is not None else ErrorCode.INTERNAL_ERROR),
                retryable=(failure.retryable if failure is not None else False),
                stage=stage,
            )
            result_status = self._pipeline_status_for_error(error, default=ModeResultStatus.FAILED)
            state.transition(
                OrchestrationState.DEPENDENCY_UNAVAILABLE
                if result_status is ModeResultStatus.DEPENDENCY_UNAVAILABLE
                else OrchestrationState.FAILED,
                reason="agent run did not complete",
            )
            return build_mode_result(
                mode=mode,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=profile.agent_id,
                idempotency_key=idempotency_key,
                status=result_status,
                run_id=run_id,
                input_format=input_format,
                input_excerpt=input_excerpt,
                agent_run=run,
                memory_usage=run.memory_used,
                applied_lesson=applied_lesson,
                state_history=state.history(),
                used_dependencies=used,
                limitations=limitations,
                failure=failure_from_error(error, stage=stage),
            )

        # Trace state transitions for executed actions and trace recording.
        if run.action_requests:
            state.transition(OrchestrationState.ACTION_VALIDATED, reason="actions validated by runtime")
            state.transition(OrchestrationState.ACTION_EXECUTED, reason="approved executor executed the action")
            state.transition(OrchestrationState.TRACE_RECORDED, reason="agent execution trace recorded")
        else:
            state.transition(OrchestrationState.TRACE_RECORDED, reason="agent trace recorded without actions")

        # ------------------------------------------------------- experience + draft
        extraction = self.extractor.extract_from_run(
            profile=profile,
            task=task,
            run=run,
            applied_lesson=applied_result,
        )
        state.transition(OrchestrationState.EXPERIENCE_EXTRACTED, reason="experience extracted from run")
        limitations.extend(extraction.notes)

        if profile.memory_policy.record_experience:
            used.append(self._memory_desc())
            try:
                self.memory.record_experience(extraction.experience)
            except PortUnavailableError as exc:
                state.transition(
                    OrchestrationState.DEPENDENCY_UNAVAILABLE, reason="memory_unavailable_recording_experience"
                )
                return early_failure(
                    MemoryDependencyUnavailableError(
                        f"Memory dependency unavailable while recording private experience: {exc.message}"[:1000],
                        retryable=True,
                    ),
                    status=ModeResultStatus.DEPENDENCY_UNAVAILABLE,
                    experience=extraction.experience,
                    agent_run=run,
                    extracted_lesson=extraction.lesson_draft,
                    applied_lesson=applied_lesson,
                )
            except Exception as exc:
                state.transition(OrchestrationState.FAILED, reason="experience_record_failed")
                return early_failure(
                    MemoryDependencyUnavailableError(
                        f"Private experience could not be recorded: {str(exc)[:400]}", retryable=False
                    ),
                    experience=extraction.experience,
                    agent_run=run,
                    extracted_lesson=extraction.lesson_draft,
                    applied_lesson=applied_lesson,
                )
        else:
            limitations.append("Experience extraction was not persisted because the profile memory policy disables recording.")

        # ----------------------------------------------------- downstream outcome
        outcome_feedback: OutcomeFeedback | None = None
        if applied_result is not None and profile.memory_policy.record_outcome:
            used.append(self._memory_desc())
            metrics: dict[str, float] = {}
            for tool_result in reversed(run.tool_results):
                for key, value in tool_result.metrics.items():
                    if key not in metrics and len(metrics) < 12:
                        try:
                            metrics[str(key)[:64]] = float(value)
                        except (TypeError, ValueError):  # pragma: no cover - defensive
                            continue
                break
            if not metrics:
                metrics = {"completed_tool_steps": float(len(run.tool_results))}
            any_completed = any(
                tr.status is ToolExecutionStatus.COMPLETED for tr in run.tool_results
            )
            if run.agent_reported_outcome is AgentReportedOutcome.SUCCESS and any_completed:
                outcome_type = OutcomeType.IMPROVED
            elif run.agent_reported_outcome in (
                AgentReportedOutcome.SUCCESS,
                AgentReportedOutcome.PARTIAL,
            ):
                outcome_type = OutcomeType.PARTIAL
            else:
                outcome_type = OutcomeType.FAILURE
            tool_statuses = ", ".join(tr.status.value for tr in run.tool_results) or "none"
            feedback = OutcomeFeedback(
                feedback_id=safe_identifier("feedback_", run_id),
                agent_id=profile.agent_id,
                run_id=run_id,
                lesson_id=applied_result.lesson.lesson_id,
                lesson_version=applied_result.lesson.version,
                scope=applied_result.lesson_draft.scope,
                outcome=outcome_type,
                metrics=metrics,
                reason=(
                    f"Agent {profile.name} applied compatible lesson {applied_result.lesson.lesson_id} "
                    f"v{applied_result.lesson.version}; agent-reported outcome {run.agent_reported_outcome.value} "
                    f"with tool statuses [{tool_statuses}]. This is measured feedback, not independent verification."
                )[:1000],
                created_at=utc_now(),
            )
            try:
                self.memory.record_outcome(feedback)
                outcome_feedback = feedback
                if self.lineage_store is not None:
                    limitations.append(
                        f"outcome_recorded:{applied_result.lesson.lesson_id}@v{applied_result.lesson.version}:{outcome_type.value}"
                    )
            except Exception as exc:
                limitations.append(
                    f"Outcome feedback could not be recorded ({type(exc).__name__}); verification continues."
                )

            if self.lineage_store is not None:
                try:
                    applied_key = (applied_result.lesson.lesson_id, applied_result.lesson.version)
                    self.lineage_store.record_decision(
                        decision_id=safe_identifier("dec_", run_id),
                        lesson_id=applied_key[0],
                        lesson_version=applied_key[1],
                        agent_id=profile.agent_id,
                        task_id=task.task_id,
                        outcome=outcome_type.value,
                        external_effect_reversible=True,
                    )
                    limitations.append(
                        f"lesson_applied:{applied_key[0]}@v{applied_key[1]}"
                        f":delivery={gate_delivery_receipts.get(applied_key, 'direct')}"
                    )
                    for delivered_key, dlv_id in gate_delivery_receipts.items():
                        if delivered_key != applied_key and len(limitations) < 19:
                            limitations.append(
                                f"lesson_unused:{delivered_key[0]}@v{delivered_key[1]}:delivery={dlv_id}:not_applied"
                            )
                except Exception as exc:
                    limitations.append(f"lineage_decision_receipt_error:{type(exc).__name__}")

        # ------------------------------------------------- candidate + verification
        if extraction.lesson_draft is None:
            state.transition(
                OrchestrationState.COMPLETED, reason="no reusable lesson draft was extracted"
            )
            return build_mode_result(
                mode=mode,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=profile.agent_id,
                idempotency_key=idempotency_key,
                status=ModeResultStatus.COMPLETED,
                run_id=run_id,
                input_format=input_format,
                input_excerpt=input_excerpt,
                experience=extraction.experience,
                agent_run=run,
                applied_lesson=applied_lesson,
                outcome_feedback=outcome_feedback,
                state_history=state.history(),
                used_dependencies=used,
                limitations=limitations,
            )

        if not policy.publish_candidate:
            state.transition(
                OrchestrationState.COMPLETED,
                reason="candidate publication disabled by execution policy",
            )
            limitations.append("Candidate publication was disabled by the execution policy; the draft was not published.")
            return build_mode_result(
                mode=mode,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=profile.agent_id,
                idempotency_key=idempotency_key,
                status=ModeResultStatus.COMPLETED,
                run_id=run_id,
                input_format=input_format,
                input_excerpt=input_excerpt,
                extracted_lesson=extraction.lesson_draft,
                experience=extraction.experience,
                agent_run=run,
                applied_lesson=applied_lesson,
                outcome_feedback=outcome_feedback,
                state_history=state.history(),
                used_dependencies=used,
                limitations=limitations,
            )

        candidate_idem = stable_key("cand", mode.value, idempotency_key, run_id)
        used.append(self._memory_desc())
        try:
            candidate = self.pipeline.publish_candidate(state, extraction.lesson_draft, candidate_idem)
        except PipelineAbort as abort:
            return self._abort_result(
                mode=mode,
                state=state,
                abort=abort,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=profile.agent_id,
                idempotency_key=idempotency_key,
                input_format=input_format,
                input_excerpt=input_excerpt,
                used=used,
                limitations=limitations,
                run_id=run_id,
                extracted_lesson=extraction.lesson_draft,
                experience=extraction.experience,
                agent_run=run,
                applied_lesson=applied_lesson,
                outcome_feedback=outcome_feedback,
            )

        if not policy.request_verification:
            state.transition(
                OrchestrationState.COMPLETED, reason="verification not requested by execution policy"
            )
            limitations.append("Independent verification was not requested; the candidate remains CANDIDATE.")
            return build_mode_result(
                mode=mode,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=profile.agent_id,
                idempotency_key=idempotency_key,
                status=ModeResultStatus.COMPLETED,
                run_id=run_id,
                input_format=input_format,
                input_excerpt=input_excerpt,
                extracted_lesson=extraction.lesson_draft,
                experience=extraction.experience,
                candidate=candidate,
                verification_requested=False,
                verification_applied=False,
                agent_run=run,
                applied_lesson=applied_lesson,
                outcome_feedback=outcome_feedback,
                state_history=state.history(),
                used_dependencies=used,
                limitations=limitations,
            )

        used.append(self._verifier_desc())
        try:
            verified = self.pipeline.verify_and_apply(state, task, candidate)
        except PipelineAbort as abort:
            return self._abort_result(
                mode=mode,
                state=state,
                abort=abort,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=profile.agent_id,
                idempotency_key=idempotency_key,
                input_format=input_format,
                input_excerpt=input_excerpt,
                used=used,
                limitations=limitations,
                run_id=run_id,
                extracted_lesson=extraction.lesson_draft,
                experience=extraction.experience,
                candidate=candidate,
                agent_run=run,
                applied_lesson=applied_lesson,
                outcome_feedback=outcome_feedback,
            )

        if (
            self.lineage_store is not None
            and verified.candidate is not None
            and verified.lifecycle_status in (LessonLifecycleStatus.VERIFIED, LessonLifecycleStatus.CONDITIONAL)
        ):
            from backend.app.transfer.candidates import ensure_applicability_contract

            try:
                contract = ensure_applicability_contract(
                    lesson=verified.candidate,
                    verifier=self.verifier,
                    lineage_store=self.lineage_store,
                )
                if contract is not None:
                    limitations.append(
                        f"applicability_contract_saved:{contract.lesson_id}@v{contract.lesson_version}"
                    )
            except Exception as exc:
                limitations.append(f"applicability_contract_error:{type(exc).__name__}")

            # Record explicit DERIVED_FROM lineage only when this child lesson was genuinely
            # built by applying the parent lesson's action (never mere prompt co-occurrence).
            if (
                applied_result is not None
                and applied_result.lesson.lesson_id != verified.candidate.lesson_id
                and applied_result.lesson_draft.action.action_id
                == verified.candidate.draft.action.action_id
            ):
                try:
                    self.lineage_store.record_derivation(
                        parent_lesson_id=applied_result.lesson.lesson_id,
                        parent_version=applied_result.lesson.version,
                        child_lesson_id=verified.candidate.lesson_id,
                        child_version=verified.candidate.version,
                        reason=(
                            f"Derived during Mode 2 run {run_id} applying "
                            f"{applied_result.lesson.lesson_id}@v{applied_result.lesson.version}"
                        ),
                    )
                    limitations.append(
                        f"derived_from:{applied_result.lesson.lesson_id}@v{applied_result.lesson.version}"
                        f"->{verified.candidate.lesson_id}@v{verified.candidate.version}"
                    )
                except Exception as exc:
                    limitations.append(f"lineage_derivation_error:{type(exc).__name__}")

        return build_mode_result(
            mode=mode,
            request_id=request_id,
            correlation_id=correlation_id,
            task_id=task.task_id,
            agent_id=profile.agent_id,
            idempotency_key=idempotency_key,
            status=verified.status,
            run_id=run_id,
            input_format=input_format,
            input_excerpt=input_excerpt,
            extracted_lesson=extraction.lesson_draft,
            experience=extraction.experience,
            candidate=verified.candidate,
            verification_report=verified.report,
            verification_requested=True,
            verification_applied=True,
            lifecycle_status=verified.lifecycle_status,
            agent_run=run,
            applied_lesson=applied_lesson,
            outcome_feedback=outcome_feedback,
            state_history=state.history(),
            used_dependencies=used,
            limitations=list(limitations) + list(verified.limitations),
        )

    # ================================================================== MODE 3
    def runbook_verify(self, request: Mode3Request) -> ModeResult:
        """Mode 3: Gamma adversarial runbook review + runbook-backed verification."""
        mode = ExecutionMode.MODE_3_RUNBOOK_VERIFY
        request_id, correlation_id, idempotency_key = _new_request_ids(request, mode)
        task = request.task
        runbook = request.runbook
        gamma = self.registry.get_for_execution("agent_gamma")
        if gamma.permitted_action_ids or gamma.maximum_tool_steps != 0:
            raise AgentRoleNotAllowedError(
                "Agent Gamma must have no permitted actions and zero tool steps for runbook review."
            )
        state = OrchestrationStateMachine(mode=mode.value)
        state.transition(OrchestrationState.CONTEXT_VALIDATED, reason="mode3 request validated")
        run_id = safe_identifier("run_", uuid.uuid4().hex[:20])
        used: list[DependencyDescriptor] = []
        limitations: list[str] = []

        if request.lesson_draft is not None:
            input_format = "LESSON_DRAFT"
            input_excerpt = f"{request.lesson_draft.title}: {request.lesson_draft.description}"
        elif request.lesson_record is not None:
            input_format = "RUNBOOK_REVIEW"
            input_excerpt = (
                f"lesson {request.lesson_record.lesson_id} v{request.lesson_record.version}: "
                f"{request.lesson_record.draft.title}"
            )
        else:
            input_format = "RUNBOOK_REVIEW"
            input_excerpt = f"{runbook.title}: {runbook.description}"

        if not policies.runbook_is_trusted_reference(runbook):
            state.transition(OrchestrationState.FAILED, reason="runbook reference not trusted")
            error = ValidationProblem(
                "Runbook must be a curated registry reference with a SHA-256 content hash."
            )
            return build_mode_result(
                mode=mode,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=gamma.agent_id,
                idempotency_key=idempotency_key,
                status=ModeResultStatus.FAILED,
                run_id=run_id,
                input_format=input_format,
                input_excerpt=input_excerpt,
                runbook=runbook,
                state_history=state.history(),
                used_dependencies=used,
                limitations=limitations,
                failure=failure_from_error(error, stage="CONTEXT_VALIDATION"),
            )

        lesson_obj: LessonDraft | LessonRecord | None = (
            request.lesson_record if request.lesson_record is not None else request.lesson_draft
        )

        # ------------------------------------------------------ Gamma adversarial review
        state.transition(OrchestrationState.AGENT_REASONING, reason="gamma runbook review started")
        used.append(self._provider_desc())
        gamma_run, gamma_review = self.runtime.run_runbook_review(
            gamma,
            task,
            runbook=runbook,
            lesson=lesson_obj,
            mode=mode,
            run_id=run_id,
            correlation_id=correlation_id,
            idempotency_key=stable_key("gamma", idempotency_key),
        )
        if gamma_run.status is not AgentRunStatus.COMPLETED or gamma_review is None:
            state.transition(OrchestrationState.FAILED, reason="gamma review failed")
            failure = gamma_run.failure
            error = TrustMemoryError(
                (failure.message if failure is not None else "Gamma runbook review did not complete."),
                code=(failure.code if failure is not None else ErrorCode.INTERNAL_ERROR),
                retryable=(failure.retryable if failure is not None else False),
                stage=(failure.stage if failure is not None else "MODEL_REASONING"),
            )
            return build_mode_result(
                mode=mode,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=gamma.agent_id,
                idempotency_key=idempotency_key,
                status=ModeResultStatus.FAILED,
                run_id=run_id,
                input_format=input_format,
                input_excerpt=input_excerpt,
                runbook=runbook,
                agent_run=gamma_run,
                state_history=state.history(),
                used_dependencies=used,
                limitations=limitations + ["Gamma runbook review did not complete."],
                failure=failure_from_error(error, stage=error.stage or "MODEL_REASONING"),
            )
        state.transition(OrchestrationState.TRACE_RECORDED, reason="gamma advisory review trace recorded")

        gamma_limitations = [
            "Gamma's runbook review is advisory only; it cannot assign lifecycle status or override the verifier."
        ]

        # ------------------------------------------------------ candidate handling
        candidate: LessonRecord | None = None
        if request.lesson_draft is not None:
            try:
                validate_action_targets_task(request.lesson_draft.action, task)
            except ActionRejectedError as exc:
                state.transition(OrchestrationState.FAILED, reason="action target rejected")
                return build_mode_result(
                    mode=mode,
                    request_id=request_id,
                    correlation_id=correlation_id,
                    task_id=task.task_id,
                    agent_id=gamma.agent_id,
                    idempotency_key=idempotency_key,
                    status=ModeResultStatus.FAILED,
                    run_id=run_id,
                    input_format=input_format,
                    input_excerpt=input_excerpt,
                    extracted_lesson=request.lesson_draft,
                    runbook=runbook,
                    gamma_review=gamma_review,
                    agent_run=gamma_run,
                    state_history=state.history(),
                    used_dependencies=used,
                    limitations=limitations + gamma_limitations,
                    failure=failure_from_error(exc, stage="ACTION_VALIDATION"),
                )
            used.append(self._memory_desc())
            try:
                candidate = self.pipeline.publish_candidate(
                    state,
                    request.lesson_draft,
                    stable_key("cand", mode.value, idempotency_key),
                )
            except PipelineAbort as abort:
                return self._abort_result(
                    mode=mode,
                    state=state,
                    abort=abort,
                    request_id=request_id,
                    correlation_id=correlation_id,
                    task_id=task.task_id,
                    agent_id=gamma.agent_id,
                    idempotency_key=idempotency_key,
                    input_format=input_format,
                    input_excerpt=input_excerpt,
                    used=used,
                    limitations=limitations + gamma_limitations,
                    run_id=run_id,
                    extracted_lesson=request.lesson_draft,
                    agent_run=gamma_run,
                    runbook=runbook,
                    gamma_review=gamma_review,
                )
        elif request.lesson_record is not None:
            candidate = request.lesson_record

        # ---------------------------------------------------- runbook verification
        if candidate is not None:
            used.append(self._verifier_desc())
            try:
                verified = self.pipeline.verify_and_apply(
                    state, task, candidate, use_runbook=True, runbook=runbook
                )
            except PipelineAbort as abort:
                return self._abort_result(
                    mode=mode,
                    state=state,
                    abort=abort,
                    request_id=request_id,
                    correlation_id=correlation_id,
                    task_id=task.task_id,
                    agent_id=gamma.agent_id,
                    idempotency_key=idempotency_key,
                    input_format=input_format,
                    input_excerpt=input_excerpt,
                    used=used,
                    limitations=limitations + gamma_limitations,
                    run_id=run_id,
                    extracted_lesson=request.lesson_draft,
                    candidate=candidate,
                    agent_run=gamma_run,
                    runbook=runbook,
                    gamma_review=gamma_review,
                )
            return build_mode_result(
                mode=mode,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=gamma.agent_id,
                idempotency_key=idempotency_key,
                status=verified.status,
                run_id=run_id,
                input_format=input_format,
                input_excerpt=input_excerpt,
                extracted_lesson=request.lesson_draft,
                candidate=verified.candidate,
                verification_report=verified.report,
                verification_requested=True,
                verification_applied=True,
                lifecycle_status=verified.lifecycle_status,
                runbook=runbook,
                runbook_comparisons=verified.runbook_comparisons,
                gamma_review=gamma_review,
                agent_run=gamma_run,
                state_history=state.history(),
                used_dependencies=used,
                limitations=list(limitations) + gamma_limitations + list(verified.limitations),
            )

        # No lesson supplied: runbook review / comparison only.
        used.append(self._verifier_desc())
        state.transition(OrchestrationState.VERIFICATION_REQUESTED, reason="runbook verification requested")
        try:
            rb = self.verifier.verify_with_runbook(task, None, runbook)
        except (PortUnavailableError, PortTimeoutError) as exc:
            state.transition(
                OrchestrationState.DEPENDENCY_UNAVAILABLE, reason="runbook verification unavailable"
            )
            error = VerificationDependencyUnavailableError(
                f"Verification dependency unavailable: {exc.message}"[:1000], retryable=True
            )
            return build_mode_result(
                mode=mode,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=gamma.agent_id,
                idempotency_key=idempotency_key,
                status=ModeResultStatus.DEPENDENCY_UNAVAILABLE,
                run_id=run_id,
                input_format=input_format,
                input_excerpt=input_excerpt,
                runbook=runbook,
                gamma_review=gamma_review,
                agent_run=gamma_run,
                verification_requested=True,
                verification_applied=False,
                state_history=state.history(),
                used_dependencies=used,
                limitations=limitations + gamma_limitations,
                failure=failure_from_error(error, stage="VERIFICATION"),
            )
        except Exception as exc:
            state.transition(OrchestrationState.FAILED, reason="runbook verification failed")
            error = VerificationFailedError(
                f"Runbook verification failed: {getattr(exc, 'message', type(exc).__name__)}"[:1000],
                code=ErrorCode.RUNBOOK_VERIFICATION_FAILED,
            )
            return build_mode_result(
                mode=mode,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=gamma.agent_id,
                idempotency_key=idempotency_key,
                status=ModeResultStatus.FAILED,
                run_id=run_id,
                input_format=input_format,
                input_excerpt=input_excerpt,
                runbook=runbook,
                gamma_review=gamma_review,
                agent_run=gamma_run,
                verification_requested=True,
                verification_applied=False,
                state_history=state.history(),
                used_dependencies=used,
                limitations=limitations + gamma_limitations,
                failure=failure_from_error(error, stage="VERIFICATION"),
            )

        state.transition(OrchestrationState.VERIFICATION_RECEIVED, reason="runbook verification received")

        # Production fail-closed on simulated runbook verification output.
        if self.settings.is_production and (
            rb.verifier_mode is ProviderMode.FAKE or rb.is_simulated
        ):
            state.transition(
                OrchestrationState.DEPENDENCY_UNAVAILABLE, reason="simulated_runbook_verification_refused"
            )
            error = VerificationDependencyUnavailableError(
                "Production mode refuses simulated (FAKE) runbook verification output; failing closed.",
                retryable=False,
            )
            return build_mode_result(
                mode=mode,
                request_id=request_id,
                correlation_id=correlation_id,
                task_id=task.task_id,
                agent_id=gamma.agent_id,
                idempotency_key=idempotency_key,
                status=ModeResultStatus.DEPENDENCY_UNAVAILABLE,
                run_id=run_id,
                input_format=input_format,
                input_excerpt=input_excerpt,
                runbook=runbook,
                gamma_review=gamma_review,
                agent_run=gamma_run,
                verification_requested=True,
                verification_applied=False,
                state_history=state.history(),
                used_dependencies=used,
                limitations=limitations + gamma_limitations,
                failure=failure_from_error(error, stage="VERIFICATION"),
            )

        state.transition(OrchestrationState.COMPLETED, reason="runbook review completed without candidate lesson")
        return build_mode_result(
            mode=mode,
            request_id=request_id,
            correlation_id=correlation_id,
            task_id=task.task_id,
            agent_id=gamma.agent_id,
            idempotency_key=idempotency_key,
            status=ModeResultStatus.COMPLETED,
            run_id=run_id,
            input_format=input_format,
            input_excerpt=input_excerpt,
            runbook=runbook,
            runbook_comparisons=list(rb.comparisons),
            gamma_review=gamma_review,
            agent_run=gamma_run,
            verification_requested=True,
            verification_applied=False,
            state_history=state.history(),
            used_dependencies=used,
            limitations=list(limitations) + gamma_limitations + list(rb.limitations),
        )


__all__ = ["ModeService"]
