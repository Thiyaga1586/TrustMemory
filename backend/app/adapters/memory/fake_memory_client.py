"""Deterministic FAKE implementation of Member 2's ``MemoryPort``.

This adapter is strictly a test/demo double:
- annotates every response with ``memory_mode=FAKE`` and ``is_simulated=True``;
- never claims to be Member 2's SQLite/retrieval/lifecycle implementation;
- enforces version-bound verification reports and conservative lifecycle rules;
- keeps private experiences private and idempotent candidate publication.
"""

from __future__ import annotations

import hashlib
import threading

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import (
    ClaimCriticality,
    ClaimVerdict,
    LifecycleRecommendation,
    LessonLifecycleStatus,
    ProviderMode,
    ScopeMatchLevel,
    SourceType,
)
from backend.app.contracts.experiences import ExperienceRecord
from backend.app.contracts.errors import ErrorCode
from backend.app.contracts.lessons import (
    LessonDraft,
    LessonRecord,
    LessonReference,
    LessonScope,
    parse_version,
)
from backend.app.contracts.retrieval import (
    ExcludedLesson,
    ExperienceReceipt,
    OutcomeFeedback,
    OutcomeReceipt,
    RelevanceComponents,
    RetrievalQuery,
    RetrievalResponse,
    RetrievalResult,
    StarterPack,
    task_context_hash,
)
from backend.app.contracts.tasks import TaskContext
from backend.app.contracts.verification import VerificationReport
from backend.app.ports.base import DependencyDescriptor
from backend.app.ports.memory_port import MemoryPort
from .exceptions import memory_conflict, memory_not_found, memory_unavailable, memory_validation

FAKE_MEMORY_ADAPTER = "FakeMemoryAdapter"
FAKE_MEMORY_SNAPSHOT = "fake-memory-snapshot-v1"


def check_lesson_scope(draft: LessonDraft, task: TaskContext) -> tuple[bool, str]:
    """Return (compatible, explanation) for a lesson draft against a task context."""
    scope = draft.scope
    if draft.fault_type is not task.fault_type or scope.fault_type is not task.fault_type:
        return (
            False,
            f"fault_type {scope.fault_type.value} is incompatible with task fault_type {task.fault_type.value}",
        )
    if scope.database_engine is not task.database_engine:
        return (
            False,
            f"database_engine {scope.database_engine.value} is incompatible with task engine {task.database_engine.value}",
        )
    if scope.workload_profile is not task.workload_profile:
        return (
            False,
            f"workload_profile {scope.workload_profile.value} is incompatible with task workload {task.workload_profile.value}",
        )
    if scope.table_size_band is not task.row_count_band:
        return (
            False,
            f"table_size_band {scope.table_size_band.value} is incompatible with task band {task.row_count_band.value}",
        )
    task_version = parse_version(task.database_version)
    try:
        if scope.minimum_database_version and task_version < parse_version(scope.minimum_database_version):
            return (
                False,
                f"task database version {task.database_version} is below the lesson minimum {scope.minimum_database_version}",
            )
        if scope.maximum_database_version and task_version > parse_version(scope.maximum_database_version):
            return (
                False,
                f"task database version {task.database_version} is above the lesson maximum {scope.maximum_database_version}",
            )
    except ValueError:
        return (False, "lesson scope contains an unparseable database version bound")
    if draft.action.fixture_id != task.fixture_id:
        return (
            False,
            f"lesson action targets fixture {draft.action.fixture_id}, not the task fixture {task.fixture_id}",
        )
    if draft.action.database_engine is not task.database_engine:
        return (False, "lesson action targets a different database engine than the task")
    return (
        True,
        "Engine, version bounds, fault type, workload profile, table size band and fixture action target are compatible.",
    )


class FakeMemoryAdapter(MemoryPort):
    """Thread-safe, deterministic in-memory fake of Member 2's collective memory."""

    def __init__(self, *, policy_version: str = "verification-policy-2026.1") -> None:
        self._policy_version = policy_version
        self._records: dict[str, LessonRecord] = {}
        self._candidate_keys: dict[str, str] = {}
        self._experiences: list[ExperienceRecord] = []
        self._outcomes: list[OutcomeFeedback] = []
        self._counter = 0
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- utilities
    def describe(self) -> DependencyDescriptor:
        return DependencyDescriptor(
            dependency="memory",
            implementation=FAKE_MEMORY_ADAPTER,
            mode=ProviderMode.FAKE,
            is_simulated=True,
            notes=(
                "Deterministic simulated collective memory. Not Member 2's SQLite storage, "
                "retrieval or lifecycle implementation."
            ),
        )

    def reset(self) -> None:
        with self._lock:
            self._records.clear()
            self._candidate_keys.clear()
            self._experiences.clear()
            self._outcomes.clear()
            self._counter = 0

    # ----------------------------------------------------------- test/demo seeds
    def seed_lesson(
        self,
        draft: LessonDraft,
        *,
        lesson_id: str | None = None,
        lifecycle_status: LessonLifecycleStatus = LessonLifecycleStatus.VERIFIED,
        verification_id: str | None = "ver_fixture_001",
    ) -> LessonRecord:
        """Seed a lesson with an explicit lifecycle status (tests/demo only)."""
        with self._lock:
            self._counter += 1
            lid = lesson_id or f"lesson_seed_{self._counter:04d}"
            now = utc_now()
            record = LessonRecord(
                lesson_id=lid,
                version=1,
                lifecycle_status=lifecycle_status,
                draft=draft,
                created_at=now,
                updated_at=now,
                verification_id=verification_id
                if lifecycle_status is not LessonLifecycleStatus.CANDIDATE
                else None,
                verification_policy_version=self._policy_version
                if lifecycle_status is not LessonLifecycleStatus.CANDIDATE
                else None,
                authority="MEMBER_2_MEMORY_SERVICE",
            )
            self._records[lid] = record
            return record

    def all_lessons(self) -> list[LessonRecord]:
        with self._lock:
            return [self._records[key] for key in sorted(self._records)]

    def experiences(self) -> list[ExperienceRecord]:
        with self._lock:
            return list(self._experiences)

    def outcomes(self) -> list[OutcomeFeedback]:
        with self._lock:
            return list(self._outcomes)

    # -------------------------------------------------------------- MemoryPort
    def _retrieval_result(self, record: LessonRecord, rank: int, explanation: str) -> RetrievalResult:
        now = utc_now()
        verification_ref = record.verification_id
        if record.lifecycle_status.value == "VERIFIED" and not verification_ref:
            verification_ref = "ver_fake_unknown"
        lesson_ref = LessonReference(
            lesson_id=record.lesson_id,
            version=record.version,
            title=record.draft.title,
            lifecycle_status=record.lifecycle_status,
            scope_match=ScopeMatchLevel.COMPATIBLE,
            verification_id=record.verification_id,
        )
        return RetrievalResult(
            lesson=lesson_ref,
            lesson_draft=record.draft,
            rank=rank,
            relevance_components=RelevanceComponents(
                semantic_similarity=0.9,
                scope_compatibility=1.0,
                lifecycle_factor=1.0,
                combined=0.95,
            ),
            scope_match_explanation=explanation[:1000],
            limitations=[
                "FAKE memory adapter: deterministic simulated retrieval result, not Member 2 retrieval.",
                f"Fake retrieval timestamp {now.isoformat()}.",
            ],
            verification_reference=verification_ref,
        )

    def retrieve_lessons(self, query: RetrievalQuery) -> RetrievalResponse:
        if not isinstance(query, RetrievalQuery):  # pragma: no cover - defensive
            raise memory_validation("retrieve_lessons requires a RetrievalQuery.")
        with self._lock:
            records = [self._records[key] for key in sorted(self._records)]
            eligible_statuses = {LessonLifecycleStatus.VERIFIED}
            if query.include_conditional:
                eligible_statuses.add(LessonLifecycleStatus.CONDITIONAL)
            results: list[RetrievalResult] = []
            excluded_reasons: list[str] = []
            excluded_count = 0
            for record in records:
                if record.lifecycle_status not in eligible_statuses:
                    excluded_count += 1
                    if len(excluded_reasons) < 10:
                        excluded_reasons.append(
                            f"{record.lesson_id}: lifecycle {record.lifecycle_status.value} is not eligible"
                        )
                    continue
                compatible, explanation = check_lesson_scope(record.draft, query.task_context)
                if not compatible:
                    excluded_count += 1
                    if len(excluded_reasons) < 10:
                        excluded_reasons.append(f"{record.lesson_id}: {explanation}")
                    continue
                results.append(self._retrieval_result(record, len(results) + 1, explanation))
                if len(results) >= query.top_k:
                    break
            return RetrievalResponse(
                request_id=query.request_id,
                results=results,
                total_considered=len(records),
                excluded_count=excluded_count,
                excluded_reasons=excluded_reasons,
                memory_snapshot_version=FAKE_MEMORY_SNAPSHOT,
                memory_mode=ProviderMode.FAKE,
                is_simulated=True,
                retrieved_at=utc_now(),
            )

    def build_starter_pack(self, agent_id: str, task: TaskContext) -> StarterPack:
        if not isinstance(task, TaskContext):  # pragma: no cover - defensive
            raise memory_validation("build_starter_pack requires a TaskContext.")
        with self._lock:
            query = RetrievalQuery(
                request_id=f"retrieval_{agent_id}_{task.task_id}"[:128],
                agent_id=agent_id,
                task_context=task,
                query_text=f"{task.fault_type.value} {task.database_engine.value} {task.query_template_id}"[:2000],
                top_k=3,
                include_conditional=False,
            )
            response = self.retrieve_lessons(query)
            excluded = [
                ExcludedLesson(
                    lesson_id=record.lesson_id,
                    version=record.version,
                    reason=(
                        f"lifecycle {record.lifecycle_status.value}"
                        if record.lifecycle_status is not LessonLifecycleStatus.VERIFIED
                        else check_lesson_scope(record.draft, task)[1]
                    )[:2000],
                )
                for record in (self._records[key] for key in sorted(self._records))
                if record.lifecycle_status is not LessonLifecycleStatus.VERIFIED
                or not check_lesson_scope(record.draft, task)[0]
            ][:20]
            digest = hashlib.sha256(task_context_hash(task).encode("ascii")).hexdigest()[:12]
            return StarterPack(
                pack_id=f"starter_pack_{agent_id}_{digest}"[:128],
                pack_version=1,
                agent_id=agent_id,
                task_context_hash=task_context_hash(task),
                lessons=response.results,
                excluded_lessons=excluded,
                onboarding_notes=[
                    "FAKE memory adapter: starter pack is simulated and deterministic.",
                    "Only scope-compatible VERIFIED lessons are included; incompatible lessons are listed as excluded.",
                ],
                generated_at=utc_now(),
                memory_snapshot_version=FAKE_MEMORY_SNAPSHOT,
                memory_mode=ProviderMode.FAKE,
                is_simulated=True,
            )

    def record_experience(self, experience: ExperienceRecord) -> ExperienceReceipt:
        if not isinstance(experience, ExperienceRecord):
            raise memory_validation("record_experience requires an ExperienceRecord.")
        with self._lock:
            self._experiences.append(experience)
            if len(self._experiences) > 500:
                self._experiences = self._experiences[-500:]
            return ExperienceReceipt(
                receipt_id=f"exp_receipt_{experience.experience_id}"[:128],
                experience_id=experience.experience_id,
                recorded=True,
                recorded_at=utc_now(),
                memory_mode=ProviderMode.FAKE,
                is_simulated=True,
            )

    def publish_candidate(self, draft: LessonDraft, idempotency_key: str) -> LessonRecord:
        if not isinstance(draft, LessonDraft):
            raise memory_validation("publish_candidate requires a LessonDraft.")
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise memory_validation("publish_candidate requires a non-empty idempotency_key.")
        with self._lock:
            existing_id = self._candidate_keys.get(idempotency_key)
            if existing_id is not None:
                return self._records[existing_id]
            self._counter += 1
            lesson_id = f"lesson_fake_{self._counter:04d}"
            now = utc_now()
            record = LessonRecord(
                lesson_id=lesson_id,
                version=1,
                lifecycle_status=LessonLifecycleStatus.CANDIDATE,
                draft=draft,
                created_at=now,
                updated_at=now,
                verification_id=None,
                verification_policy_version=None,
                idempotency_key=idempotency_key,
                authority="MEMBER_2_MEMORY_SERVICE",
            )
            self._records[lesson_id] = record
            self._candidate_keys[idempotency_key] = lesson_id
            return record

    def get_lesson(self, lesson_id: str, version: int | None = None) -> LessonRecord:
        with self._lock:
            record = self._records.get(lesson_id)
        if record is None:
            raise memory_not_found(f"Lesson '{str(lesson_id)[:64]}' was not found in fake memory.")
        if version is not None and version != record.version:
            raise memory_not_found(
                f"Lesson '{lesson_id[:64]}' version {version} was not found in fake memory."
            )
        return record

    def apply_verification_report(self, report: VerificationReport) -> LessonRecord:
        if not isinstance(report, VerificationReport):
            raise memory_validation("apply_verification_report requires a VerificationReport.")
        with self._lock:
            record = self._records.get(report.lesson_id)
            if record is None:
                raise memory_not_found(
                    f"Verification report references unknown lesson '{report.lesson_id[:64]}'."
                )
            if report.lesson_version != record.version:
                raise memory_conflict(
                    "Verification report is bound to lesson version "
                    f"{report.lesson_version} but stored lesson is version {record.version}.",
                    code=ErrorCode.VERIFICATION_SCOPE_MISMATCH,
                )
            if report.policy_version != self._policy_version:
                raise memory_conflict(
                    "Verification report policy_version is stale or does not match the memory policy.",
                    code=ErrorCode.VERIFICATION_FAILED,
                )
            claim_ids = {claim.claim_id for claim in record.draft.claims}
            assessed_ids = {assessment.claim_id for assessment in report.claim_assessments}
            if claim_ids != assessed_ids:
                missing = sorted(claim_ids - assessed_ids)
                extra = sorted(assessed_ids - claim_ids)
                raise memory_conflict(
                    "Verification report must assess every lesson claim exactly once "
                    f"(missing={missing[:4]}, extra={extra[:4]}).",
                    code=ErrorCode.VERIFICATION_SCOPE_MISMATCH,
                )
            if (
                record.verification_id == report.verification_id
                and record.lifecycle_status is not LessonLifecycleStatus.CANDIDATE
            ):
                return record
            recommendation = report.recommendation.recommended_status
            verdict_by_claim = {item.claim_id: item.verdict for item in report.claim_assessments}
            any_contradicted = any(
                verdict is ClaimVerdict.CONTRADICTED for verdict in verdict_by_claim.values()
            )
            any_insufficient = any(
                verdict is ClaimVerdict.INSUFFICIENT_EVIDENCE for verdict in verdict_by_claim.values()
            )
            critical_insufficient = any(
                claim.criticality is ClaimCriticality.CRITICAL
                and verdict_by_claim.get(claim.claim_id) is ClaimVerdict.INSUFFICIENT_EVIDENCE
                for claim in record.draft.claims
            )
            if recommendation is LifecycleRecommendation.VERIFIED:
                if any_contradicted:
                    final_status = LessonLifecycleStatus.NEEDS_REVIEW
                elif critical_insufficient:
                    final_status = LessonLifecycleStatus.CONDITIONAL
                elif any_insufficient:
                    final_status = LessonLifecycleStatus.CONDITIONAL
                else:
                    final_status = LessonLifecycleStatus.VERIFIED
            elif recommendation is LifecycleRecommendation.CONDITIONAL:
                final_status = (
                    LessonLifecycleStatus.NEEDS_REVIEW
                    if any_contradicted
                    else LessonLifecycleStatus.CONDITIONAL
                )
            elif recommendation is LifecycleRecommendation.NEEDS_REVIEW:
                final_status = LessonLifecycleStatus.NEEDS_REVIEW
            elif recommendation is LifecycleRecommendation.QUARANTINED:
                final_status = LessonLifecycleStatus.QUARANTINED
            else:  # pragma: no cover - enum exhaustiveness
                final_status = LessonLifecycleStatus.NEEDS_REVIEW
            now = utc_now()
            if now < record.created_at:  # pragma: no cover - defensive
                now = record.created_at
            updated_payload = record.model_dump(mode="json")
            updated_payload.update(
                {
                    "lifecycle_status": final_status.value,
                    "updated_at": now,
                    "verification_id": report.verification_id,
                    "verification_policy_version": report.policy_version,
                }
            )
            updated = LessonRecord.model_validate(updated_payload)
            self._records[record.lesson_id] = updated
            return updated

    def record_outcome(self, feedback: OutcomeFeedback) -> OutcomeReceipt:
        if not isinstance(feedback, OutcomeFeedback):
            raise memory_validation("record_outcome requires an OutcomeFeedback.")
        with self._lock:
            if feedback.lesson_id not in self._records:
                raise memory_not_found(
                    f"Outcome feedback references unknown lesson '{feedback.lesson_id[:64]}'."
                )
            self._outcomes.append(feedback)
            if len(self._outcomes) > 500:
                self._outcomes = self._outcomes[-500:]
            return OutcomeReceipt(
                receipt_id=f"outcome_receipt_{feedback.feedback_id}"[:128],
                feedback_id=feedback.feedback_id,
                recorded=True,
                recorded_at=utc_now(),
                memory_mode=ProviderMode.FAKE,
                is_simulated=True,
            )


__all__ = [
    "FAKE_MEMORY_ADAPTER",
    "FAKE_MEMORY_SNAPSHOT",
    "FakeMemoryAdapter",
    "check_lesson_scope",
]
