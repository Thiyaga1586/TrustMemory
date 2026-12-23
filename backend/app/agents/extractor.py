"""Experience and lesson-draft extraction from completed agent runs and raw traces.

Extraction only proposes untrusted ``LessonDraft`` objects. It never assigns lifecycle
status, verdicts, confidence or trust scores, and never turns raw SQL/code into an
action. A run whose agent claims SUCCESS without a completed executor result is rejected
as an unsupported claim.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.app.contracts.actions import ActionSpec, CreateIndexAction
from backend.app.contracts.agents import AgentProfile, AgentRun
from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import (
    AgentReportedOutcome,
    AgentRunStatus,
    ClaimCriticality,
    ClaimType,
    EvidenceType,
    SourceType,
    ToolExecutionStatus,
)
from backend.app.contracts.experiences import EnvironmentScope, ExperienceRecord
from backend.app.contracts.lessons import (
    LessonClaim,
    LessonDraft,
    LessonScope,
)
from backend.app.contracts.modes import ExternalTracePayload
from backend.app.contracts.provenance import Provenance
from backend.app.contracts.tasks import TaskContext
from backend.app.core.errors import ExtractionError
from backend.app.providers.response_models import ExtractionResponse
from .safety import safe_identifier


@dataclass
class ExtractionOutcome:
    experience: ExperienceRecord
    lesson_draft: LessonDraft | None = None
    notes: list[str] = field(default_factory=list)


def make_provenance(
    *,
    task: TaskContext,
    source_agent_id: str,
    source_run_id: str,
    source_type: SourceType,
    source_reference: str,
    prompt_version: str,
    provider: str,
    model_id: str,
    execution_trace_reference: str,
    created_at: Any | None = None,
) -> Provenance:
    return Provenance(
        source_agent_id=source_agent_id,
        source_run_id=source_run_id,
        source_task_id=task.task_id,
        source_type=source_type,
        source_reference=(source_reference or "unspecified source")[:2000],
        created_at=created_at or utc_now(),
        prompt_version=prompt_version,
        provider=provider[:128],
        model_id=model_id[:128],
        execution_trace_reference=execution_trace_reference[:128],
    )


def scope_from_task(task: TaskContext) -> LessonScope:
    """Conditional scope derived from the task's verified fixture metadata."""
    return LessonScope(
        database_engine=task.database_engine,
        minimum_database_version=None,
        maximum_database_version=None,
        fault_type=task.fault_type,
        workload_profile=task.workload_profile,
        query_pattern=f"fixture query template {task.query_template_id}",
        table_size_band=task.row_count_band,
        required_conditions=[
            f"fixture {task.fixture_id} is available",
            f"query template is {task.query_template_id}",
            f"workload profile is {task.workload_profile.value}",
        ],
        avoid_conditions=[
            f"workload is not {task.workload_profile.value}",
            f"database engine is not {task.database_engine.value}",
            f"fixture is not {task.fixture_id}",
        ],
    )


def _base_claims(task: TaskContext, action_id: str) -> list[LessonClaim]:
    return [
        LessonClaim(
            claim_id="claim_001",
            statement=(
                f"Executing {action_id} on fixture {task.fixture_id} addresses {task.fault_type.value} "
                f"for query template {task.query_template_id}."
            )[:500],
            claim_type=ClaimType.PERFORMANCE,
            criticality=ClaimCriticality.CRITICAL,
            expected_observation="measured latency or cost metric improves over the baseline",
            required_fixture_conditions=[
                f"fixture {task.fixture_id} at database version {task.database_version}"
            ],
            required_evidence_types=[EvidenceType.TOOL_RESULT, EvidenceType.SANDBOX_RUN],
        ),
        LessonClaim(
            claim_id="claim_002",
            statement=(
                f"The result set of {task.query_template_id} remains unchanged after executing "
                f"{action_id} on fixture {task.fixture_id}."
            )[:500],
            claim_type=ClaimType.CORRECTNESS,
            criticality=ClaimCriticality.CRITICAL,
            expected_observation="result checksum matches the unexecuted baseline",
            required_fixture_conditions=[f"baseline result checksum for {task.query_template_id}"],
            required_evidence_types=[EvidenceType.TOOL_RESULT, EvidenceType.SANDBOX_RUN],
        ),
        LessonClaim(
            claim_id="claim_003",
            statement=(
                f"This lesson applies only to {task.workload_profile.value} workloads on "
                f"{task.database_engine.value} fixture {task.fixture_id} and must not be generalized."
            )[:500],
            claim_type=ClaimType.SCOPE,
            criticality=ClaimCriticality.CRITICAL,
            expected_observation="retrieval excludes incompatible engines, workloads and fixtures",
            required_fixture_conditions=[f"scope metadata for fixture {task.fixture_id}"],
            required_evidence_types=[EvidenceType.SCHEMA_VALIDATION, EvidenceType.EXECUTION_TRACE],
        ),
    ]


def _expected_effects_for(action: ActionSpec, task: TaskContext) -> list[str]:
    if isinstance(action, CreateIndexAction) and action.expected_effects:
        return list(action.expected_effects)[:8]
    return [f"improve {task.fault_type.value} for {task.query_template_id} on fixture {task.fixture_id}"]


class ExperienceExtractor:
    """Builds private experiences and conditional lesson drafts from typed inputs."""

    def extract_from_run(
        self,
        *,
        profile: AgentProfile,
        task: TaskContext,
        run: AgentRun,
        applied_lesson: Any | None = None,
    ) -> ExtractionOutcome:
        notes: list[str] = []
        observations: list[str] = []
        failed_attempts: list[str] = []
        successful_steps: list[str] = []
        for index, result in enumerate(run.tool_results, start=1):
            observations.append(
                (
                    f"Executor result {index} [{result.status.value}, simulated={result.simulated}]: "
                    f"{result.summary}"
                )[:240]
            )
            for obs in result.observations[:3]:
                if len(observations) < 12:
                    observations.append(str(obs)[:240])
            if result.status is ToolExecutionStatus.COMPLETED:
                successful_steps.append(
                    (
                        f"Executed {result.action_id.value} through the approved executor "
                        f"(simulated={result.simulated})"
                    )[:240]
                )
            else:
                failed_attempts.append(
                    (
                        f"{result.action_id.value} ended {result.status.value}: "
                        f"{result.error_code or 'UNKNOWN'}"
                    )[:240]
                )
        observations.append(
            f"Agent-reported outcome (not independent verification): {run.agent_reported_outcome.value}"[:240]
        )
        if not observations:
            observations = [
                (
                    f"Agent run {run.run_id} reported {run.agent_reported_outcome.value} "
                    "without a tool result."
                )[:240]
            ]
        experience = EnvironmentScope(
            database_engine=task.database_engine,
            database_version=task.database_version,
            workload_profile=task.workload_profile,
            fixture_id=task.fixture_id,
            query_template_id=task.query_template_id,
            table_ids=list(task.table_ids),
            row_count_band=task.row_count_band,
            constraints=list(task.constraints),
        )
        completed_at = run.completed_at or utc_now()
        summary_core = run.execution_summary or (
            f"Agent {profile.name} reported {run.agent_reported_outcome.value} for task {task.task_id}."
        )
        experience_record = ExperienceRecord(
            experience_id=safe_identifier("exp_", run.run_id),
            agent_id=profile.agent_id,
            run_id=run.run_id,
            task_id=task.task_id,
            summary=f"{profile.name} run {run.run_id}: {summary_core}"[:1500],
            observations=observations[:12],
            failed_attempts=failed_attempts[:8],
            successful_steps=successful_steps[:8],
            environment_scope=experience,
            provenance=make_provenance(
                task=task,
                source_agent_id=profile.agent_id,
                source_run_id=run.run_id,
                source_type=SourceType.AGENT_RUN,
                source_reference=f"{run.run_id}: {summary_core}"[:2000],
                prompt_version=run.prompt_version,
                provider=run.model_metadata.provider,
                model_id=run.model_metadata.model_id,
                execution_trace_reference=f"trace_{run.run_id}",
                created_at=completed_at,
            ),
            created_at=completed_at,
        )

        draft = self._draft_from_run(profile=profile, task=task, run=run, notes=notes)
        return ExtractionOutcome(experience=experience_record, lesson_draft=draft, notes=notes)

    # ------------------------------------------------------------------ drafts
    def _draft_from_run(
        self,
        *,
        profile: AgentProfile,
        task: TaskContext,
        run: AgentRun,
        notes: list[str],
    ) -> LessonDraft | None:
        if run.status is not AgentRunStatus.COMPLETED:
            notes.append("Run did not complete; no reusable lesson draft was extracted.")
            return None
        if run.agent_reported_outcome is AgentReportedOutcome.ABSTAINED:
            notes.append("Agent abstained; no lesson draft was extracted.")
            return None
        completed = [
            (action, result)
            for action, result in zip(run.action_requests, run.tool_results)
            if result.status is ToolExecutionStatus.COMPLETED
        ]
        if not completed:
            if run.agent_reported_outcome is AgentReportedOutcome.SUCCESS:
                notes.append(
                    "Rejected unsupported success claim: agent reported SUCCESS without any completed tool result."
                )
            else:
                notes.append("No completed tool result; no reusable lesson draft was extracted.")
            return None
        if run.agent_reported_outcome is AgentReportedOutcome.FAILURE:
            notes.append("Agent reported FAILURE; no reusable lesson draft was extracted from a failed attempt.")
            return None
        action, result = completed[-1] if len(completed) > 1 else completed[0]
        action_id = action.action_id.value
        completed_at = run.completed_at or utc_now()
        description = (
            f"For {task.workload_profile.value} {task.database_engine.value} {task.database_version} "
            f"workloads on fixture {task.fixture_id}, executing {action_id} for {task.fault_type.value} "
            f"on {task.query_template_id} is proposed as a conditional lesson. The run's executor "
            f"reported {result.status.value} (simulated={result.simulated}); all claims still require "
            "independent verification before reuse."
        )[:2000]
        if len(description) < 10:  # pragma: no cover - defensive
            description = f"Conditional lesson extracted from agent run {run.run_id} on {task.task_id}."
        provenance = make_provenance(
            task=task,
            source_agent_id=profile.agent_id,
            source_run_id=run.run_id,
            source_type=SourceType.AGENT_RUN,
            source_reference=(
                f"{run.run_id}: executed {action_id} with simulated={result.simulated}; "
                f"agent reported {run.agent_reported_outcome.value}"
            ),
            prompt_version=run.prompt_version,
            provider=run.model_metadata.provider,
            model_id=run.model_metadata.model_id,
            execution_trace_reference=f"trace_{run.run_id}",
            created_at=completed_at,
        )
        draft = LessonDraft(
            title=f"{action_id} for {task.fault_type.value} on {task.database_engine.value} ({task.workload_profile.value})"[:160],
            description=description,
            fault_type=task.fault_type,
            scope=scope_from_task(task),
            preconditions=[
                f"fixture {task.fixture_id} is available",
                f"database version is {task.database_version}",
                f"workload profile is {task.workload_profile.value}",
            ],
            avoid_when=[
                f"database engine is not {task.database_engine.value}",
                f"workload is not {task.workload_profile.value}",
                f"fixture is not {task.fixture_id}",
            ],
            action=action,
            expected_effects=_expected_effects_for(action, task)[:10],
            claims=_base_claims(task, action_id),
            provenance=provenance,
            reference_evidence=[],
        )
        return draft

    def draft_from_extraction_response(
        self,
        response: ExtractionResponse,
        *,
        task: TaskContext,
        provenance: Provenance,
    ) -> LessonDraft:
        if response.abstain:
            raise ExtractionError(
                "The extraction model declined to extract a lesson: the source does not support a reusable draft."
            )
        if (
            response.action is None
            or response.scope is None
            or response.fault_type is None
            or response.title is None
            or response.description is None
        ):  # pragma: no cover - ExtractionResponse validator enforces this
            raise ExtractionError("Extraction response is missing required lesson fields.")
        expected = list(response.expected_effects)[:10]
        if not expected:
            expected = _expected_effects_for(response.action, task)
        try:
            return LessonDraft(
                title=response.title[:160],
                description=response.description[:2000],
                fault_type=response.fault_type,
                scope=response.scope,
                preconditions=list(response.preconditions)[:10],
                avoid_when=list(response.avoid_when)[:10],
                action=response.action,
                expected_effects=expected,
                claims=list(response.claims)[:12],
                provenance=provenance,
            )
        except ValueError as exc:
            raise ExtractionError(f"Extraction response did not produce a valid lesson draft: {exc}") from None

    def draft_from_external_trace_payload(
        self,
        payload: ExternalTracePayload,
        *,
        task: TaskContext,
        provenance: Provenance,
    ) -> LessonDraft:
        if payload.proposed_action is None:
            raise ExtractionError(
                "Structured trace did not include a typed allow-listed action; raw SQL or prose is never converted into an action."
            )
        action = payload.proposed_action
        action_id = action.action_id.value
        diagnosis = payload.diagnosis.strip()
        observed = payload.observed_result.strip()
        try:
            claims = _base_claims(task, action_id)
            claims[0] = LessonClaim(
                claim_id="claim_001",
                statement=f"{diagnosis} Observed result: {observed}"[:500],
                claim_type=ClaimType.PERFORMANCE,
                criticality=ClaimCriticality.CRITICAL,
                expected_observation=observed[:500],
                required_fixture_conditions=[f"fixture {task.fixture_id}"],
                required_evidence_types=[EvidenceType.TOOL_RESULT, EvidenceType.EXECUTION_TRACE],
            )
            return LessonDraft(
                title=f"{action_id} for {task.fault_type.value} on {task.database_engine.value} ({task.workload_profile.value})"[:160],
                description=(
                    f"Conditional draft extracted from an external trace for task {task.task_id}: "
                    f"{diagnosis} Observed result: {observed}"
                )[:2000],
                fault_type=task.fault_type,
                scope=scope_from_task(task),
                preconditions=[
                    f"fixture {task.fixture_id} is available",
                    *[str(item)[:240] for item in payload.environment_notes[:4]],
                ][:10],
                avoid_when=[
                    f"database engine is not {task.database_engine.value}",
                    f"workload is not {task.workload_profile.value}",
                ],
                action=action,
                expected_effects=_expected_effects_for(action, task)[:10],
                claims=claims,
                provenance=provenance,
            )
        except ValueError as exc:
            raise ExtractionError(f"External trace payload did not produce a valid lesson draft: {exc}") from None


__all__ = [
    "ExperienceExtractor",
    "ExtractionOutcome",
    "make_provenance",
    "scope_from_task",
]
