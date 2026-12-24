"""Request/response models of the Member 2 memory API.

Shared contracts (``LessonDraft``, ``LessonRecord``, ``RetrievalQuery``, ``StarterPack``
...) are used as-is; the models here only wrap them or expose Member 2 read models
(trust assessments, conflicts, audit events) that are not shared contracts.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field, model_validator

from backend.app.contracts.base import Identifier, StrictModel
from backend.app.contracts.enums import LessonLifecycleStatus
from backend.app.contracts.experiences import ExperienceRecord
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.tasks import TaskContext
from backend.app.memory.conflicts import ConflictRecord, DetectionReport
from backend.app.memory.enums import (
    AuditEntityType,
    AuditEventType,
    ConflictResolution,
    ConflictSeverity,
    ConflictStatus,
    ConflictType,
    MemoryTier,
)
from backend.app.memory.repositories import AuditEvent
from backend.app.memory.trust import FreshnessAnchor, FreshnessLevel, TrustAssessment, TrustLevel

Key = str  # opaque key, validated by the repositories (1..128 chars, no control chars)


# ----------------------------------------------------------------- lessons / episodes
class CandidatePublishRequest(StrictModel):
    draft: LessonDraft
    idempotency_key: str = Field(min_length=1, max_length=128)
    memory_tier: MemoryTier = MemoryTier.SHARED
    actor: Identifier | None = None


class LessonVersionRequest(StrictModel):
    draft: LessonDraft
    idempotency_key: str = Field(min_length=1, max_length=128)
    expected_current_version: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=2000)
    actor: Identifier | None = None


class LessonWriteResponse(StrictModel):
    record: LessonRecord
    created: bool
    memory_tier: MemoryTier


class LessonView(StrictModel):
    record: LessonRecord
    memory_tier: MemoryTier


class LessonListResponse(StrictModel):
    lessons: list[LessonView]
    count: int
    limit: int
    offset: int


class LessonHitView(StrictModel):
    record: LessonRecord
    memory_tier: MemoryTier
    score: float | None = None  # BM25 relevance for searches (higher is better)


class LessonExplorerResponse(StrictModel):
    """Knowledge Explorer page: browse (no ``query``) or free-text search."""

    query: str | None = None
    lessons: list[LessonHitView]
    count: int
    limit: int
    offset: int
    has_more: bool
    next_offset: int | None = None


class LessonHistoryResponse(StrictModel):
    """Versions oldest first; ``total`` counts every stored version of the lesson."""

    lesson_id: Identifier
    versions: list[LessonRecord]
    count: int = 0
    total: int = 0
    limit: int = 0
    offset: int = 0
    has_more: bool = False
    next_offset: int | None = None


class EpisodeListResponse(StrictModel):
    agent_id: Identifier
    episodes: list[ExperienceRecord]
    count: int


class TransitionRequest(StrictModel):
    to_status: LessonLifecycleStatus
    reason: str = Field(min_length=1, max_length=2000)
    expected_status: LessonLifecycleStatus | None = None
    actor: Identifier | None = None


# ----------------------------------------------------------------- retrieval
class StarterPackRequest(StrictModel):
    agent_id: Identifier
    task: TaskContext
    top_k: int = Field(default=3, ge=1, le=10)
    include_conditional: bool = False


# ----------------------------------------------------------------- audit
class AuditEventView(StrictModel):
    event_seq: int
    event_id: str
    event_type: AuditEventType
    entity_type: AuditEntityType
    entity_id: str
    lesson_id: str | None = None
    lesson_version: int | None = None
    from_status: LessonLifecycleStatus | None = None
    to_status: LessonLifecycleStatus | None = None
    actor: str
    reason: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    correlation_id: str | None = None
    occurred_at: datetime | None = None

    @classmethod
    def of(cls, event: AuditEvent) -> "AuditEventView":
        return cls(
            event_seq=event.event_seq,
            event_id=event.event_id,
            event_type=event.event_type,
            entity_type=event.entity_type,
            entity_id=event.entity_id,
            lesson_id=event.lesson_id,
            lesson_version=event.lesson_version,
            from_status=event.from_status,
            to_status=event.to_status,
            actor=event.actor,
            reason=event.reason,
            details=dict(event.details),
            correlation_id=event.correlation_id,
            occurred_at=event.occurred_at,
        )


class AuditHistoryResponse(StrictModel):
    """The latest ``limit`` events (before ``before_seq``), oldest first.

    ``has_more``: older events exist; request them with ``before_seq=next_before_seq``.
    """

    entity_type: AuditEntityType | None = None
    entity_id: str
    events: list[AuditEventView]
    count: int
    limit: int | None = None
    before_seq: int | None = None
    has_more: bool = False
    next_before_seq: int | None = None


# ----------------------------------------------------------------- trust
class TrustComponentsView(StrictModel):
    verification: float
    provenance: float
    outcome: float
    lifecycle_cap: float


class OutcomeSummaryView(StrictModel):
    counts: dict[str, int]
    evidence_weight: float
    distinct_agents: int


class TrustAssessmentView(StrictModel):
    lesson_id: str
    version: int
    lifecycle_status: LessonLifecycleStatus
    policy_version: str
    assessed_at: datetime
    trust_level: TrustLevel
    trust_score: float
    effective_score: float
    freshness: float
    freshness_level: FreshnessLevel
    freshness_anchor: FreshnessAnchor
    evidence_age_days: float
    components: TrustComponentsView
    outcomes: OutcomeSummaryView
    verification_id: str | None = None
    simulated_verification: bool
    missing_evidence: list[str]
    reasons: list[str]

    @classmethod
    def of(cls, item: TrustAssessment) -> "TrustAssessmentView":
        return cls(
            lesson_id=item.lesson_id,
            version=item.version,
            lifecycle_status=item.lifecycle_status,
            policy_version=item.policy_version,
            assessed_at=item.assessed_at,
            trust_level=item.trust_level,
            trust_score=item.trust_score,
            effective_score=item.effective_score,
            freshness=item.freshness,
            freshness_level=item.freshness_level,
            freshness_anchor=item.freshness_anchor,
            evidence_age_days=item.evidence_age_days,
            components=TrustComponentsView(
                verification=item.components.verification,
                provenance=item.components.provenance,
                outcome=item.components.outcome,
                lifecycle_cap=item.components.lifecycle_cap,
            ),
            outcomes=OutcomeSummaryView(
                counts={kind.value: count for kind, count in item.outcomes.counts.items()},
                evidence_weight=item.outcomes.evidence_weight,
                distinct_agents=item.outcomes.distinct_agents,
            ),
            verification_id=item.verification_id,
            simulated_verification=item.simulated_verification,
            missing_evidence=list(item.missing_evidence),
            reasons=list(item.reasons),
        )


class TrustListResponse(StrictModel):
    """Current lessons ordered by lesson_id, one page at a time."""

    assessments: list[TrustAssessmentView]
    count: int
    limit: int = 0
    offset: int = 0
    has_more: bool = False
    next_offset: int | None = None


# ----------------------------------------------------------------- conflicts
class AffectedVersion(StrictModel):
    lesson_id: str
    version: int


class ConflictView(StrictModel):
    conflict_id: str
    conflict_type: ConflictType
    status: ConflictStatus
    severity: ConflictSeverity
    lesson_id: str
    lesson_version: int
    other_lesson_id: str | None = None
    other_lesson_version: int | None = None
    affected_versions: list[AffectedVersion]
    is_current: bool
    description: str
    evidence: dict[str, Any]
    detected_by: str
    detected_at: datetime
    updated_at: datetime
    resolution: ConflictResolution | None = None
    resolution_notes: str | None = None
    resolved_by: str | None = None
    resolved_at: datetime | None = None

    @classmethod
    def of(cls, record: ConflictRecord) -> "ConflictView":
        return cls(
            conflict_id=record.conflict_id,
            conflict_type=record.conflict_type,
            status=record.status,
            severity=record.severity,
            lesson_id=record.lesson_id,
            lesson_version=record.lesson_version,
            other_lesson_id=record.other_lesson_id,
            other_lesson_version=record.other_lesson_version,
            affected_versions=[AffectedVersion(lesson_id=lid, version=ver) for lid, ver in record.affected_versions],
            is_current=record.is_current,
            description=record.description,
            evidence=dict(record.evidence),
            detected_by=record.detected_by,
            detected_at=record.detected_at,
            updated_at=record.updated_at,
            resolution=record.resolution,
            resolution_notes=record.resolution_notes,
            resolved_by=record.resolved_by,
            resolved_at=record.resolved_at,
        )


class ConflictListResponse(StrictModel):
    conflicts: list[ConflictView]
    count: int
    limit: int = 0
    offset: int = 0
    has_more: bool = False
    next_offset: int | None = None


class DetectConflictsRequest(StrictModel):
    """Omit ``lesson_id`` for a bounded scan of current lessons.

    A scan checks at most the configured number of lessons per call; when the response
    says ``complete: false``, repeat the request with ``start_after = next_cursor``.
    ``max_lessons`` can only lower the configured bound.
    """

    lesson_id: Identifier | None = None
    version: int | None = Field(default=None, ge=1)
    detected_by: Identifier | None = None
    start_after: Identifier | None = None
    max_lessons: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _version_needs_lesson(self) -> "DetectConflictsRequest":
        if self.version is not None and self.lesson_id is None:
            raise ValueError("version requires lesson_id")
        if self.lesson_id is not None and (self.start_after is not None or self.max_lessons is not None):
            raise ValueError("start_after and max_lessons apply only to a scan (without lesson_id)")
        return self


class DetectionReportView(StrictModel):
    """Lists hold at most ``max_report_items`` each; the ``*_count`` fields are exact."""

    scope: str  # "lesson" or "all"
    lessons_checked: int
    created: list[ConflictView]
    existing: list[ConflictView]
    superseded: list[ConflictView]
    created_count: int = 0
    existing_count: int = 0
    superseded_count: int = 0
    truncated: bool = False
    pairs_compared: int = 0
    stale_skipped: int = 0
    batches: int = 0
    complete: bool = True
    next_cursor: str | None = None

    @classmethod
    def of(cls, report: DetectionReport, *, scope: str, max_items: int | None = None) -> "DetectionReportView":
        def cap(items: list[ConflictRecord]) -> list[ConflictView]:
            return [ConflictView.of(r) for r in (items if max_items is None else items[:max_items])]

        superseded_count = (
            report.superseded_total if report.superseded_total is not None else len(report.superseded)
        )
        return cls(
            scope=scope,
            lessons_checked=report.lessons_checked,
            created=cap(report.created),
            existing=cap(report.existing),
            superseded=cap(report.superseded),
            created_count=len(report.created),
            existing_count=len(report.existing),
            superseded_count=superseded_count,
            truncated=max_items is not None
            and (len(report.created) > max_items or len(report.existing) > max_items or superseded_count > max_items),
            pairs_compared=report.pairs_compared,
            stale_skipped=report.stale_skipped,
            batches=report.batches,
            complete=report.complete,
            next_cursor=report.next_cursor,
        )


class ConflictReviewRequest(StrictModel):
    reason: str | None = Field(default=None, max_length=2000)
    actor: Identifier | None = None


class ConflictResolveRequest(StrictModel):
    resolution: ConflictResolution
    notes: str = Field(min_length=1, max_length=2000)
    expected_status: ConflictStatus | None = None
    actor: Identifier | None = None


class ConflictDismissRequest(StrictModel):
    notes: str = Field(min_length=1, max_length=2000)
    expected_status: ConflictStatus | None = None
    actor: Identifier | None = None


class ConflictReopenRequest(StrictModel):
    reason: str = Field(min_length=1, max_length=2000)
    actor: Identifier | None = None


# ----------------------------------------------------------------- identity
class PrincipalView(StrictModel):
    """Who the caller is authenticated as; this ID is the actor written to the audit log."""

    principal_id: str
    roles: list[str]
    agent_id: str | None = None
    auth_mode: str
    permissions: dict[str, bool]


# ----------------------------------------------------------------- diagnostics
class SearchIndexView(StrictModel):
    lesson_versions: int
    indexed_rows: int
    missing_rows: int
    orphaned_rows: int
    in_sync: bool


class MemoryStatusView(StrictModel):
    service: str = "trustmemory-member2-memory"
    memory_mode: str = "LIVE"
    sqlite_version: str
    schema_version: int
    latest_schema_version: int
    schema_up_to_date: bool
    journal_mode: str
    foreign_keys: bool
    fts5_available: bool
    search_index: SearchIndexView
    verification_policy_version: str
    trust_policy_version: str
    conflict_scan_limits: dict[str, int] = Field(default_factory=dict)


__all__ = [name for name in dir() if name.endswith(("Request", "Response", "View")) or name == "AffectedVersion"]
