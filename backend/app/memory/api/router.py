"""Member 2 collective-memory HTTP API (``/api/v1/memory``).

Thin layer over the existing services: every endpoint authenticates the caller
(``security.get_principal``), authorizes the operation, validates input with the shared
contracts or the models in ``schemas.py``, calls one service method and maps
``PortError``s to the standard ``ErrorResponse`` envelope (``MemoryRoute``).

Audit identity: the authenticated principal is the only actor written to the audit log.
``actor`` / ``detected_by`` fields in request bodies are accepted only when they equal
the principal (403 otherwise). Writes pass ``X-Correlation-ID`` to the audit log.
Following the existing API, only GET and POST are used.

Resource limits: every list endpoint is bounded by a validated ``limit`` and paginates
(``offset``/``next_offset``, or ``before_seq``/``next_before_seq`` for append-only audit
history); repositories read at most ``limit + 1`` rows. Conflict scans are bounded and
resumable (``ConflictScanLimits``). The verification policy comes from the ``Settings``
passed to ``create_app`` (``policy_version_for``).
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, Path, Query, Request, Response

from backend.app.contracts.enums import LessonLifecycleStatus
from backend.app.contracts.experiences import ExperienceRecord
from backend.app.contracts.lessons import LessonRecord
from backend.app.contracts.retrieval import (
    ExperienceReceipt,
    OutcomeFeedback,
    OutcomeReceipt,
    RetrievalQuery,
    RetrievalResponse,
    StarterPack,
)
from backend.app.contracts.verification import VerificationReport
from backend.app.memory.enums import AuditEntityType, ConflictSeverity, ConflictStatus, ConflictType, MemoryTier
from backend.app.memory.lifecycle.outcomes import MAX_OUTCOME_PAGE
from backend.app.memory.repositories import MAX_AUDIT_PAGE, AuditPage
from backend.app.memory.repositories.lessons import MAX_HISTORY_PAGE
from backend.app.memory.trust.service import MAX_TRUST_PAGE
from backend.app.memory.conflicts.repository import MAX_CONFLICT_PAGE
from backend.app.memory.retrieval.explorer import MAX_EXPLORER_PAGE, MAX_SEARCH_TEXT

from .errors import MemoryRoute
from .schemas import (
    PrincipalView,
    AuditEventView,
    LessonExplorerResponse,
    LessonHitView,
    AuditHistoryResponse,
    CandidatePublishRequest,
    ConflictDismissRequest,
    ConflictListResponse,
    ConflictReopenRequest,
    ConflictResolveRequest,
    ConflictReviewRequest,
    ConflictView,
    DetectConflictsRequest,
    DetectionReportView,
    EpisodeListResponse,
    LessonHistoryResponse,
    LessonListResponse,
    LessonVersionRequest,
    LessonView,
    LessonWriteResponse,
    MemoryStatusView,
    SearchIndexView,
    StarterPackRequest,
    TransitionRequest,
    TrustAssessmentView,
    TrustListResponse,
)
from .security import (
    MemoryApiSecurity,
    MemoryForbiddenError,
    Principal,
    Role,
    actor_for,
    get_principal,
    get_security,
    require_agent_or_roles,
    require_own_agent,
    require_roles,
)
from .services import MemoryServices, correlation_id_of, get_memory_services, policy_version_for

router = APIRouter(prefix="/memory", tags=["memory"], route_class=MemoryRoute)

Services = MemoryServices
_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:\-]*$"


def _id_path() -> Any:
    """A fresh ``Path`` per parameter: FastAPI binds a FieldInfo to the first parameter using it."""
    return Path(min_length=1, max_length=128, pattern=_ID_PATTERN)


def _id_query(*, required: bool = True) -> Any:
    """Identifier query parameter validated by FastAPI (422 before any authorization check)."""
    if required:
        return Query(min_length=1, max_length=128, pattern=_ID_PATTERN)
    return Query(default=None, min_length=1, max_length=128, pattern=_ID_PATTERN)


def _version_query() -> Any:
    return Query(default=None, ge=1)


def _limit_query(default: int, maximum: int) -> Any:
    return Query(default=default, ge=1, le=maximum, description=f"Page size (1-{maximum}).")


def _offset_query() -> Any:
    return Query(default=0, ge=0, le=1_000_000, description="Items to skip; use next_offset from the previous page.")


def _before_seq_query() -> Any:
    return Query(default=None, ge=1, description="Only events older than this event_seq (use next_before_seq).")


def _audit_response(
    page: AuditPage, *, entity_id: str, entity_type: AuditEntityType | None = None
) -> AuditHistoryResponse:
    return AuditHistoryResponse(
        entity_type=entity_type,
        entity_id=entity_id,
        events=[AuditEventView.of(e) for e in page.events],
        count=len(page.events),
        limit=page.limit,
        before_seq=page.before_seq,
        has_more=page.has_more,
        next_before_seq=page.next_before_seq,
    )


def _status(response: Response, created: bool) -> None:
    response.status_code = 201 if created else 200


def _require_not_other_agent(principal: Principal, agent_id: str, *, action: str) -> None:
    """Agent-bound credentials may only act as their own agent; operator principals may act for any."""
    if principal.any_agent or principal.agent_id is None or principal.agent_id == agent_id:
        return
    raise MemoryForbiddenError(f"{action} as another agent is not allowed.", stage="AUTHORIZATION")


# ================================================================== diagnostics
@router.get("/status", response_model=MemoryStatusView, summary="Collective memory database status")
def memory_status(
    request: Request,
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> MemoryStatusView:
    status = services.db.status()
    index = services.search_index.status()
    return MemoryStatusView(
        sqlite_version=status.sqlite_version,
        schema_version=status.schema_version,
        latest_schema_version=status.latest_schema_version,
        schema_up_to_date=status.schema_up_to_date,
        journal_mode=status.journal_mode,
        foreign_keys=status.foreign_keys,
        fts5_available=status.fts5.available,
        search_index=SearchIndexView(
            lesson_versions=index.lesson_versions,
            indexed_rows=index.indexed_rows,
            missing_rows=index.missing_rows,
            orphaned_rows=index.orphaned_rows,
            in_sync=index.in_sync,
        ),
        verification_policy_version=policy_version_for(request, services),
        trust_policy_version=services.trust.policy.version,
        conflict_scan_limits=asdict(services.detector.limits),
    )


@router.get("/whoami", response_model=PrincipalView, summary="The authenticated principal and what it may do")
def whoami(principal: Principal = Depends(get_principal), security: MemoryApiSecurity = Depends(get_security)) -> PrincipalView:
    """Lets UIs show the acting identity (the audit actor) and hide actions the caller may not perform.

    Purely informational: every endpoint still enforces its own authorization.
    """
    return PrincipalView(
        principal_id=principal.principal_id,
        roles=sorted(role.value for role in principal.roles),
        agent_id=principal.agent_id,
        auth_mode=security.mode,
        permissions={
            "review_conflicts": principal.has(Role.CONFLICT_REVIEWER),
            "read_conflict_history": principal.has(Role.AUDITOR, Role.CONFLICT_REVIEWER),
            "curate_lessons": principal.has(Role.CURATOR),
            "read_audit": principal.has(Role.AUDITOR),
        },
    )


# ================================================================== episodes (private, owner-only)
@router.post("/episodes", response_model=ExperienceReceipt, summary="Record a private episode (agent: own only)")
def record_episode(
    experience: ExperienceRecord,
    request: Request,
    response: Response,
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> ExperienceReceipt:
    require_own_agent(principal, experience.agent_id, action="Recording an episode")
    result = services.episodes.save_episode(experience, correlation_id=correlation_id_of(request))
    _status(response, result.created)
    return ExperienceReceipt(
        receipt_id=f"exp_receipt_{result.record.experience_id}"[:128],
        experience_id=result.record.experience_id,
        recorded=True,
        recorded_at=result.recorded_at,
    )


@router.get("/episodes", response_model=EpisodeListResponse, summary="List own private episodes")
def list_episodes(
    agent_id: str = _id_query(),
    task_id: str | None = _id_query(required=False),
    limit: int = Query(default=50, ge=1, le=200),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> EpisodeListResponse:
    require_own_agent(principal, agent_id, action="Reading episodes")
    episodes = services.episodes.list_episodes(agent_id=agent_id, task_id=task_id, limit=limit)
    return EpisodeListResponse(agent_id=agent_id, episodes=episodes, count=len(episodes))


@router.get("/episodes/{experience_id}", response_model=ExperienceRecord, summary="Read one own private episode")
def get_episode(
    experience_id: str = _id_path(),
    agent_id: str = _id_query(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> ExperienceRecord:
    require_own_agent(principal, agent_id, action="Reading episodes")
    return services.episodes.get_episode(experience_id, agent_id=agent_id)


# ================================================================== lessons
@router.post("/lessons/candidates", response_model=LessonWriteResponse, summary="Publish a candidate lesson")
def publish_candidate(
    body: CandidatePublishRequest,
    request: Request,
    response: Response,
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> LessonWriteResponse:
    actor = actor_for(principal, body.actor)
    if body.memory_tier is MemoryTier.REFERENCE:
        require_roles(principal, Role.CURATOR, action="Publishing a REFERENCE-tier lesson")
    else:
        require_agent_or_roles(
            principal, body.draft.provenance.source_agent_id, Role.CURATOR, action="Publishing a candidate lesson"
        )
    result = services.lessons.publish_candidate(
        body.draft,
        body.idempotency_key,
        memory_tier=body.memory_tier,
        actor=actor,
        correlation_id=correlation_id_of(request),
    )
    _status(response, result.created)
    return LessonWriteResponse(record=result.record, created=result.created, memory_tier=result.memory_tier)


@router.get("/lessons", response_model=LessonListResponse, summary="Browse current lesson versions")
def list_lessons(
    lifecycle_status: LessonLifecycleStatus | None = Query(default=None),
    memory_tier: MemoryTier | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> LessonListResponse:
    items = services.lessons.list_lessons(
        lifecycle_status=lifecycle_status, memory_tier=memory_tier, limit=limit, offset=offset
    )
    return LessonListResponse(
        lessons=[LessonView(record=record, memory_tier=tier) for record, tier in items],
        count=len(items),
        limit=limit,
        offset=offset,
    )


@router.get(
    "/explorer/lessons",
    response_model=LessonExplorerResponse,
    summary="Knowledge Explorer: browse or full-text search current lessons (any lifecycle status)",
)
def explore_lessons(
    q: str | None = Query(default=None, max_length=MAX_SEARCH_TEXT, description="Free text (FTS5/BM25)."),
    lifecycle_status: LessonLifecycleStatus | None = Query(default=None),
    memory_tier: MemoryTier | None = Query(default=None),
    limit: int = _limit_query(25, MAX_EXPLORER_PAGE),
    offset: int = _offset_query(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> LessonExplorerResponse:
    text = (q or "").strip()
    filters = {"lifecycle_status": lifecycle_status, "memory_tier": memory_tier, "limit": limit, "offset": offset}
    page = services.explorer.search(text, **filters) if text else services.explorer.browse(**filters)
    return LessonExplorerResponse(
        query=text or None,
        lessons=[LessonHitView(record=h.record, memory_tier=h.memory_tier, score=h.score) for h in page.items],
        count=len(page.items),
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
        next_offset=page.next_offset,
    )


@router.get("/lessons/{lesson_id}", response_model=LessonView, summary="Read a lesson (current or given version)")
def get_lesson(
    lesson_id: str = _id_path(),
    version: int | None = _version_query(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> LessonView:
    record = services.lessons.get_lesson(lesson_id, version)
    return LessonView(record=record, memory_tier=services.lessons.get_memory_tier(lesson_id))


@router.get("/lessons/{lesson_id}/versions", response_model=LessonHistoryResponse, summary="Lesson version history")
def lesson_history(
    lesson_id: str = _id_path(),
    limit: int = _limit_query(50, MAX_HISTORY_PAGE),
    offset: int = _offset_query(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> LessonHistoryResponse:
    page, total = services.lessons.get_lesson_history_page(lesson_id, limit=limit, offset=offset)
    return LessonHistoryResponse(
        lesson_id=lesson_id,
        versions=page.items,
        count=len(page.items),
        total=total,
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
        next_offset=page.next_offset,
    )


@router.post(
    "/lessons/{lesson_id}/versions", response_model=LessonWriteResponse, summary="Create a new lesson version (curator)"
)
def create_version(
    body: LessonVersionRequest,
    request: Request,
    response: Response,
    lesson_id: str = _id_path(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> LessonWriteResponse:
    actor = actor_for(principal, body.actor)
    require_roles(principal, Role.CURATOR, action="Creating a lesson version")
    result = services.lessons.create_version(
        lesson_id,
        body.draft,
        idempotency_key=body.idempotency_key,
        expected_current_version=body.expected_current_version,
        actor=actor,
        reason=body.reason,
        correlation_id=correlation_id_of(request),
    )
    _status(response, result.created)
    return LessonWriteResponse(record=result.record, created=result.created, memory_tier=result.memory_tier)


# ================================================================== lifecycle
@router.post(
    "/lessons/{lesson_id}/versions/{version}/transition",
    response_model=LessonRecord,
    summary="Manual lifecycle transition (curator)",
)
def transition_status(
    body: TransitionRequest,
    request: Request,
    lesson_id: str = _id_path(),
    version: int = Path(ge=1),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> LessonRecord:
    actor = actor_for(principal, body.actor)
    require_roles(principal, Role.CURATOR, action="Changing lesson lifecycle status")
    return services.lifecycle.transition_status(
        lesson_id,
        version,
        body.to_status,
        reason=body.reason,
        actor=actor,
        expected_status=body.expected_status,
        correlation_id=correlation_id_of(request),
    )


@router.post(
    "/verification-reports",
    response_model=LessonRecord,
    summary="Apply a Member 3 VerificationReport (verifier)",
)
def apply_verification_report(
    report: VerificationReport,
    request: Request,
    principal: Principal = Depends(get_principal),
    security: MemoryApiSecurity = Depends(get_security),
    services: Services = Depends(get_memory_services),
) -> LessonRecord:
    require_roles(principal, Role.VERIFIER, action="Submitting a verification report")
    # The app's Settings decide the verification policy; the HTTP security config decides
    # whether simulated reports are accepted (rejections are still audited).
    lifecycle = services.lifecycle_for(
        policy_version=policy_version_for(request, services),
        accept_simulated_reports=security.accept_simulated_reports,
    )
    return lifecycle.apply_verification_report(
        report, actor=principal.principal_id, correlation_id=correlation_id_of(request)
    )


@router.get(
    "/lessons/{lesson_id}/lifecycle", response_model=AuditHistoryResponse, summary="Lifecycle transition history"
)
def lifecycle_history(
    lesson_id: str = _id_path(),
    limit: int = _limit_query(200, MAX_AUDIT_PAGE),
    before_seq: int | None = _before_seq_query(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> AuditHistoryResponse:
    services.lessons.get_memory_tier(lesson_id)  # 404 for unknown lessons
    page = services.lifecycle.lifecycle_history_page(lesson_id, limit=limit, before_seq=before_seq)
    return _audit_response(page, entity_id=lesson_id, entity_type=AuditEntityType.LESSON_VERSION)


@router.post("/outcomes", response_model=OutcomeReceipt, summary="Record a measured outcome (agent: own only)")
def record_outcome(
    feedback: OutcomeFeedback,
    request: Request,
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> OutcomeReceipt:
    require_own_agent(principal, feedback.agent_id, action="Recording an outcome")
    return services.outcomes.record_outcome(feedback, correlation_id=correlation_id_of(request))


@router.get(
    "/lessons/{lesson_id}/outcomes",
    response_model=list[OutcomeFeedback],
    summary="Outcome history (paginated; see X-Has-More / X-Next-Offset)",
)
def list_outcomes(
    response: Response,
    lesson_id: str = _id_path(),
    version: int | None = _version_query(),
    limit: int = _limit_query(100, MAX_OUTCOME_PAGE),
    offset: int = _offset_query(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> list[OutcomeFeedback]:
    services.lessons.get_memory_tier(lesson_id)
    page = services.outcomes.list_outcomes_page(lesson_id, version=version, limit=limit, offset=offset)
    # The body stays a plain list (existing response shape); paging metadata goes in headers.
    response.headers["X-Has-More"] = "true" if page.has_more else "false"
    if page.next_offset is not None:
        response.headers["X-Next-Offset"] = str(page.next_offset)
    return page.items


# ================================================================== retrieval
@router.post("/retrieve", response_model=RetrievalResponse, summary="Scope-aware FTS5/BM25 lesson retrieval")
def retrieve_lessons(
    query: RetrievalQuery,
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> RetrievalResponse:
    _require_not_other_agent(principal, query.agent_id, action="Retrieving lessons")
    return services.retrieval.retrieve_lessons(query)


@router.post("/starter-packs", response_model=StarterPack, summary="Build a StarterPack for an agent and task")
def build_starter_pack(
    body: StarterPackRequest,
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> StarterPack:
    _require_not_other_agent(principal, body.agent_id, action="Building a starter pack")
    return services.retrieval.build_starter_pack(
        body.agent_id, body.task, top_k=body.top_k, include_conditional=body.include_conditional
    )


# ================================================================== trust
@router.get("/trust", response_model=TrustListResponse, summary="Trust/freshness of current lessons (paginated)")
def list_trust(
    limit: int = _limit_query(50, MAX_TRUST_PAGE),
    offset: int = _offset_query(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> TrustListResponse:
    page = services.trust.assess_page(limit=limit, offset=offset)
    items = [TrustAssessmentView.of(a) for a in page.items]
    return TrustListResponse(
        assessments=items,
        count=len(items),
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
        next_offset=page.next_offset,
    )


@router.get("/lessons/{lesson_id}/trust", response_model=TrustAssessmentView, summary="Trust/freshness of a lesson")
def lesson_trust(
    lesson_id: str = _id_path(),
    version: int | None = _version_query(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> TrustAssessmentView:
    return TrustAssessmentView.of(services.trust.assess_lesson(lesson_id, version))


# ================================================================== conflicts
@router.post(
    "/conflicts/detect", response_model=DetectionReportView, summary="Detect conflicts (conflict_reviewer)"
)
def detect_conflicts(
    body: DetectConflictsRequest,
    request: Request,
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> DetectionReportView:
    detected_by = actor_for(principal, body.detected_by, field_name="detected_by")
    require_roles(principal, Role.CONFLICT_REVIEWER, action="Running conflict detection")
    max_items = services.detector.limits.max_report_items
    if body.lesson_id is None:
        report = services.detector.scan(
            start_after=body.start_after,
            max_lessons=body.max_lessons,
            detected_by=detected_by,
            correlation_id=correlation_id_of(request),
            superseded_limit=max_items,
        )
        return DetectionReportView.of(report, scope="all", max_items=max_items)
    report = services.detector.detect_for_lesson(
        body.lesson_id,
        body.version,
        detected_by=detected_by,
        correlation_id=correlation_id_of(request),
        superseded_limit=max_items,
    )
    return DetectionReportView.of(report, scope="lesson", max_items=max_items)


@router.get("/conflicts", response_model=ConflictListResponse, summary="List conflicts")
def list_conflicts(
    status: ConflictStatus | None = Query(default=None),
    lesson_id: str | None = _id_query(required=False),
    conflict_type: ConflictType | None = Query(default=None),
    severity: ConflictSeverity | None = Query(default=None),
    current_only: bool = Query(default=False),
    limit: int = _limit_query(200, MAX_CONFLICT_PAGE),
    offset: int = _offset_query(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> ConflictListResponse:
    page = services.conflicts.list_conflicts_page(
        status=status,
        lesson_id=lesson_id,
        conflict_type=conflict_type,
        severity=severity,
        current_only=current_only,
        limit=limit,
        offset=offset,
    )
    return ConflictListResponse(
        conflicts=[ConflictView.of(r) for r in page.items],
        count=len(page.items),
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
        next_offset=page.next_offset,
    )


@router.get("/conflicts/{conflict_id}", response_model=ConflictView, summary="Read a conflict")
def get_conflict(
    conflict_id: str = _id_path(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> ConflictView:
    return ConflictView.of(services.conflicts.get_conflict(conflict_id))


@router.post("/conflicts/{conflict_id}/review", response_model=ConflictView, summary="Start reviewing a conflict")
def review_conflict(
    body: ConflictReviewRequest,
    request: Request,
    conflict_id: str = _id_path(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> ConflictView:
    actor = actor_for(principal, body.actor)
    require_roles(principal, Role.CONFLICT_REVIEWER, action="Reviewing a conflict")
    return ConflictView.of(
        services.conflicts.start_review(
            conflict_id, actor=actor, reason=body.reason, correlation_id=correlation_id_of(request)
        )
    )


@router.post("/conflicts/{conflict_id}/resolve", response_model=ConflictView, summary="Resolve a conflict")
def resolve_conflict(
    body: ConflictResolveRequest,
    request: Request,
    conflict_id: str = _id_path(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> ConflictView:
    actor = actor_for(principal, body.actor)
    require_roles(principal, Role.CONFLICT_REVIEWER, action="Resolving a conflict")
    return ConflictView.of(
        services.conflicts.resolve(
            conflict_id,
            body.resolution,
            notes=body.notes,
            actor=actor,
            expected_status=body.expected_status,
            correlation_id=correlation_id_of(request),
        )
    )


@router.post("/conflicts/{conflict_id}/dismiss", response_model=ConflictView, summary="Dismiss a false positive")
def dismiss_conflict(
    body: ConflictDismissRequest,
    request: Request,
    conflict_id: str = _id_path(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> ConflictView:
    actor = actor_for(principal, body.actor)
    require_roles(principal, Role.CONFLICT_REVIEWER, action="Dismissing a conflict")
    return ConflictView.of(
        services.conflicts.dismiss(
            conflict_id,
            notes=body.notes,
            actor=actor,
            expected_status=body.expected_status,
            correlation_id=correlation_id_of(request),
        )
    )


@router.post("/conflicts/{conflict_id}/reopen", response_model=ConflictView, summary="Reopen a closed conflict")
def reopen_conflict(
    body: ConflictReopenRequest,
    request: Request,
    conflict_id: str = _id_path(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> ConflictView:
    actor = actor_for(principal, body.actor)
    require_roles(principal, Role.CONFLICT_REVIEWER, action="Reopening a conflict")
    return ConflictView.of(
        services.conflicts.reopen(conflict_id, reason=body.reason, actor=actor, correlation_id=correlation_id_of(request))
    )


@router.get("/conflicts/{conflict_id}/history", response_model=AuditHistoryResponse, summary="Conflict audit history")
def conflict_history(
    conflict_id: str = _id_path(),
    limit: int = _limit_query(200, MAX_AUDIT_PAGE),
    before_seq: int | None = _before_seq_query(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> AuditHistoryResponse:
    require_roles(principal, Role.AUDITOR, Role.CONFLICT_REVIEWER, action="Reading conflict audit history")
    services.conflicts.get_conflict(conflict_id)  # 404 for unknown conflicts
    page = services.conflicts.history_page(conflict_id, limit=limit, before_seq=before_seq)
    return _audit_response(page, entity_id=conflict_id, entity_type=AuditEntityType.CONFLICT)


# ================================================================== audit (auditor)
@router.get("/audit/lessons/{lesson_id}", response_model=AuditHistoryResponse, summary="All audit events of a lesson")
def lesson_audit(
    lesson_id: str = _id_path(),
    limit: int = _limit_query(200, MAX_AUDIT_PAGE),
    before_seq: int | None = _before_seq_query(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> AuditHistoryResponse:
    require_roles(principal, Role.AUDITOR, action="Reading the audit log")
    services.lessons.get_memory_tier(lesson_id)
    page = services.audit.page_for_lesson(lesson_id, limit=limit, before_seq=before_seq)
    return _audit_response(page, entity_id=lesson_id)


@router.get(
    "/audit/{entity_type}/{entity_id}", response_model=AuditHistoryResponse, summary="Audit events of any entity"
)
def entity_audit(
    entity_type: AuditEntityType,
    entity_id: str = Path(min_length=1, max_length=128),
    limit: int = _limit_query(200, MAX_AUDIT_PAGE),
    before_seq: int | None = _before_seq_query(),
    principal: Principal = Depends(get_principal),
    services: Services = Depends(get_memory_services),
) -> AuditHistoryResponse:
    require_roles(principal, Role.AUDITOR, action="Reading the audit log")
    if entity_type is AuditEntityType.EPISODE:
        # Episodes are private: their audit trail is not exposed through the shared audit endpoint.
        from backend.app.memory.db import MemoryValidationError

        raise MemoryValidationError("Episode audit events are not exposed through the shared audit endpoint.")
    page = services.audit.page_for_entity(entity_type, entity_id, limit=limit, before_seq=before_seq)
    return _audit_response(page, entity_id=entity_id, entity_type=entity_type)


__all__ = ["router"]
