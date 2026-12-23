"""Assembles validated ``ModeResult`` envelopes from orchestration artefacts."""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from backend.app.contracts.agents import AgentRun, MemoryUsageSummary
from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import (
    AgentReportedOutcome,
    ClaimCriticality,
    ClaimType,
    ExecutionMode,
    LessonLifecycleStatus,
    ModeResultStatus,
    ProviderMode,
)
from backend.app.contracts.errors import AgentExecutionFailure
from backend.app.contracts.experiences import ExperienceRecord
from backend.app.contracts.lessons import LessonDraft, LessonRecord, LessonReference
from backend.app.contracts.modes import (
    ClaimOutcomeView,
    ModeResult,
    StateTransitionRecord,
)
from backend.app.contracts.retrieval import OutcomeFeedback
from backend.app.contracts.traces import TraceEvent
from backend.app.contracts.verification import (
    GammaReview,
    RunbookClaimComparison,
    RunbookReference,
    VerificationReport,
)
from backend.app.ports.base import DependencyDescriptor
from backend.app.providers.base import redact_diagnostic


def build_claim_views(
    draft: LessonDraft | None,
    report: VerificationReport | None,
) -> list[ClaimOutcomeView]:
    if draft is None:
        return []
    assessments = {}
    if report is not None:
        assessments = {item.claim_id: item for item in report.claim_assessments}
    views: list[ClaimOutcomeView] = []
    for claim in draft.claims[:20]:
        assessment = assessments.get(claim.claim_id)
        views.append(
            ClaimOutcomeView(
                claim_id=claim.claim_id,
                statement=claim.statement[:500],
                claim_type=claim.claim_type,
                criticality=claim.criticality,
                verdict=assessment.verdict if assessment is not None else None,
                rationale=(assessment.rationale[:1500] if assessment is not None else None),
                evidence_ids=(list(assessment.evidence_ids)[:12] if assessment is not None else []),
                limitations=(list(assessment.limitations)[:8] if assessment is not None else []),
            )
        )
    return views


def dependency_simulation_summary(
    descriptors: Iterable[DependencyDescriptor],
) -> tuple[bool, list[str]]:
    """Return (simulated, notes) for the dependencies actually used in one mode run."""
    seen: set[str] = set()
    notes: list[str] = []
    simulated = False
    for descriptor in descriptors:
        if descriptor.mode is ProviderMode.FAKE and descriptor.is_simulated:
            simulated = True
            label = f"{descriptor.dependency}: {descriptor.implementation} (FAKE simulated)"
            if label not in seen and len(notes) < 9:
                seen.add(label)
                notes.append(label[:240])
    if simulated and len(notes) < 10:
        notes.append("Simulated FAKE dependencies were used; results are not proof of real verification or execution.")
    return simulated, notes


def _clean_limitations(items: Sequence[str] | None) -> list[str]:
    if not items:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item).strip()
        if not text:
            continue
        text = text[:1000]
        if text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
        if len(cleaned) >= 20:
            break
    return cleaned


def build_mode_result(
    *,
    mode: ExecutionMode,
    request_id: str,
    correlation_id: str,
    task_id: str,
    agent_id: str,
    idempotency_key: str,
    status: ModeResultStatus,
    run_id: str | None = None,
    input_format: str | None = None,
    input_excerpt: str | None = None,
    extracted_lesson: LessonDraft | None = None,
    experience: ExperienceRecord | None = None,
    candidate: LessonRecord | None = None,
    verification_report: VerificationReport | None = None,
    verification_requested: bool = False,
    verification_applied: bool = False,
    lifecycle_status: LessonLifecycleStatus | None = None,
    runbook: RunbookReference | None = None,
    runbook_comparisons: Sequence[RunbookClaimComparison] | None = None,
    gamma_review: GammaReview | None = None,
    agent_run: AgentRun | None = None,
    agent_reported_outcome: AgentReportedOutcome | None = None,
    memory_usage: MemoryUsageSummary | None = None,
    applied_lesson: LessonReference | None = None,
    outcome_feedback: OutcomeFeedback | None = None,
    trace_events: Sequence[TraceEvent] | None = None,
    state_history: Sequence[StateTransitionRecord] | None = None,
    used_dependencies: Sequence[DependencyDescriptor] = (),
    limitations: Sequence[str] | None = None,
    failure: AgentExecutionFailure | None = None,
    simulated: bool | None = None,
    simulation_notes: Sequence[str] | None = None,
) -> ModeResult:
    if agent_run is not None:
        agent_reported_outcome = agent_run.agent_reported_outcome
        if memory_usage is None:
            memory_usage = agent_run.memory_used
        if trace_events is None:
            trace_events = agent_run.trace_events
        if run_id is None:
            run_id = agent_run.run_id
    if lifecycle_status is None and candidate is not None:
        lifecycle_status = candidate.lifecycle_status

    draft_for_claims = candidate.draft if candidate is not None else extracted_lesson
    claims = build_claim_views(draft_for_claims, verification_report)

    computed_simulated, computed_notes = dependency_simulation_summary(used_dependencies)
    final_notes: list[str] = []
    for note in list(simulation_notes or []) + computed_notes:
        text = str(note).strip()[:240]
        if text and text not in final_notes and len(final_notes) < 10:
            final_notes.append(text)
    final_simulated = bool(simulated) if simulated is not None else computed_simulated
    if final_simulated and not final_notes:
        final_notes = ["Simulated FAKE dependencies were used."]

    safe_excerpt: str | None = None
    if input_excerpt:
        safe_excerpt = redact_diagnostic(input_excerpt, limit=500)

    return ModeResult(
        mode=mode,
        request_id=request_id,
        correlation_id=correlation_id,
        task_id=task_id,
        agent_id=agent_id,
        run_id=run_id,
        idempotency_key=idempotency_key[:128],
        status=status,
        input_format=input_format,  # type: ignore[arg-type]
        input_excerpt=safe_excerpt,
        extracted_lesson=extracted_lesson,
        experience=experience,
        candidate=candidate,
        verification_report=verification_report,
        verification_requested=verification_requested,
        verification_applied=verification_applied,
        lifecycle_status=lifecycle_status,
        claims=claims,
        limitations=_clean_limitations(limitations),
        runbook=runbook,
        runbook_comparisons=list(runbook_comparisons or [])[:20],
        gamma_review=gamma_review,
        agent_run=agent_run,
        agent_reported_outcome=agent_reported_outcome,
        memory_usage=memory_usage,
        applied_lesson=applied_lesson,
        outcome_feedback=outcome_feedback,
        trace_events=list(trace_events or [])[:300],
        state_history=list(state_history or [])[:80],
        simulated=final_simulated,
        simulation_notes=final_notes[:10],
        failure=failure,
        created_at=utc_now(),
    )


__all__ = [
    "build_claim_views",
    "build_mode_result",
    "dependency_simulation_summary",
]
