"""Scope-aware lesson retrieval and StarterPack construction (SQLite FTS5 / BM25).

Pipeline, all inside one read snapshot so ranking and returned lessons agree:

1. **Lifecycle filter** - for each lesson pick its newest version whose status is
   eligible (``VERIFIED``, plus ``CONDITIONAL`` when requested). Lessons with none are
   excluded *before* ranking.
2. **Scope filter** - Member 1's ``check_lesson_scope`` is applied to that version;
   incompatible lessons are excluded with its explanation.
3. **Ranking** - compatible lessons are scored with FTS5 ``bm25()`` over the
   ``lesson_search`` index (weighted columns) plus query-term coverage. Scope-compatible
   lessons that match no term are kept (ranked last) and say so in ``limitations``.

Trust scoring and conflict handling are deliberately not part of this module.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import LessonLifecycleStatus, ProviderMode, ScopeMatchLevel
from backend.app.contracts.lessons import LessonRecord, LessonReference
from backend.app.contracts.retrieval import (
    ExcludedLesson,
    RelevanceComponents,
    RetrievalQuery,
    RetrievalResponse,
    RetrievalResult,
    StarterPack,
    task_context_hash,
)
from backend.app.contracts.tasks import TaskContext
from backend.app.domain.scope import check_lesson_scope
from backend.app.memory.db import MemoryDatabase, current_schema_version
from backend.app.memory.enums import MemoryTier
from backend.app.memory.repositories._base import Clock, RepositoryBase, require_identifier, revalidate
from backend.app.memory.repositories.lessons import LessonRepository
from backend.app.memory.repositories.verification_refs import VerificationReference, find_verification_reference

from backend.app.memory.trust import (
    FreshnessLevel,
    TrustAssessment,
    TrustLevel,
    TrustService,
    assess_trust,
)

from .index import bm25_scores, term_coverage
from .query import query_terms

#: Contribution of each lifecycle status to ``RelevanceComponents.lifecycle_factor``.
LIFECYCLE_FACTORS: dict[LessonLifecycleStatus, float] = {
    LessonLifecycleStatus.VERIFIED: 1.0,
    LessonLifecycleStatus.CONDITIONAL: 0.6,
}
STARTER_PACK_TOP_K = 3
MAX_LIMITATIONS = 10
MAX_EXCLUDED_REASONS = 10
MAX_EXCLUDED_LESSONS = 20
SHORT_TEXT = 240
MEDIUM_TEXT = 2000


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= SHORT_TEXT else text[: SHORT_TEXT - 3] + "..."


def _score(value: float) -> float:
    return round(min(1.0, max(0.0, value)), 6)


def eligible_statuses(include_conditional: bool) -> frozenset[LessonLifecycleStatus]:
    if include_conditional:
        return frozenset({LessonLifecycleStatus.VERIFIED, LessonLifecycleStatus.CONDITIONAL})
    return frozenset({LessonLifecycleStatus.VERIFIED})


@dataclass(frozen=True)
class Exclusion:
    lesson_id: str
    version: int
    reason: str
    kind: str  # "lifecycle" | "scope" | "rank"


@dataclass
class _Candidate:
    record: LessonRecord
    rowid: int
    memory_tier: MemoryTier
    explanation: str
    newer_versions: list[tuple[int, LessonLifecycleStatus]] = field(default_factory=list)
    verification: VerificationReference | None = None
    trust: TrustAssessment | None = None
    matched: bool = False
    bm25: float = 0.0
    coverage: float = 0.0
    components: RelevanceComponents | None = None


@dataclass(frozen=True)
class Ranking:
    """Full outcome of one retrieval pass (before ``top_k`` is applied)."""

    ranked: list[_Candidate]
    exclusions: list[Exclusion]
    total_considered: int
    snapshot_version: str
    terms: tuple[str, ...]
    used_task_terms: bool


def task_query_text(task: TaskContext) -> str:
    """Query text derived from a task (used by starter packs and as a fallback)."""
    parts = [
        task.fault_type.value,
        task.database_engine.value,
        task.workload_profile.value,
        task.query_template_id,
        *task.table_ids,
        task.description,
    ]
    return " ".join(parts)[:MEDIUM_TEXT]


def trust_limitations(assessment: TrustAssessment | None) -> list[str]:
    """Warnings first (LOW/UNTRUSTED trust, AGING/STALE freshness), then a one-line summary."""
    if assessment is None:
        return []
    notes: list[str] = []
    level = assessment.trust_level
    if level in (TrustLevel.LOW, TrustLevel.UNTRUSTED):
        why = (assessment.reasons or assessment.missing_evidence or ("insufficient supporting evidence",))[0]
        notes.append(
            f"WARNING: {level.value} trust (effective score {assessment.effective_score:.2f}): {why} "
            "Do not apply without independent checks."
        )
    age = assessment.evidence_age_days
    anchor = assessment.freshness_anchor.value.lower()
    if assessment.freshness_level is FreshnessLevel.STALE:
        notes.append(
            f"WARNING: STALE evidence - newest {anchor} evidence is {age:.0f} days old "
            f"(freshness {assessment.freshness:.2f}); re-verify before relying on this lesson."
        )
    elif assessment.freshness_level is FreshnessLevel.AGING:
        notes.append(
            f"WARNING: AGING evidence - newest {anchor} evidence is {age:.0f} days old "
            f"(freshness {assessment.freshness:.2f}); confirm it still holds."
        )
    notes.append(
        f"Trust {level.value} (effective score {assessment.effective_score:.2f}, {assessment.policy_version}); "
        f"freshness {assessment.freshness_level.value} ({age:.0f} days since newest {anchor} evidence)."
    )
    return notes


class RetrievalService(RepositoryBase):
    """Member 2's live implementation of ``retrieve_lessons`` and ``build_starter_pack``."""

    def __init__(
        self,
        db: MemoryDatabase,
        *,
        clock: Clock = utc_now,
        lessons: LessonRepository | None = None,
        trust: TrustService | None = None,
    ) -> None:
        super().__init__(db, clock=clock)
        self._lessons = lessons or LessonRepository(db, clock=clock)
        self._trust = trust or TrustService(db, clock=clock, lessons=self._lessons)

    # ------------------------------------------------------------------ public API
    def retrieve_lessons(self, query: RetrievalQuery, *, conn: sqlite3.Connection | None = None) -> RetrievalResponse:
        query = revalidate(query, RetrievalQuery, what="RetrievalQuery")
        with self._read(conn) as c:
            ranking = self._rank(c, query.task_context, query.query_text, query.include_conditional)
        return self._response(query, ranking)

    def build_starter_pack(
        self,
        agent_id: str,
        task: TaskContext,
        *,
        top_k: int = STARTER_PACK_TOP_K,
        include_conditional: bool = False,
        conn: sqlite3.Connection | None = None,
    ) -> StarterPack:
        agent_id = require_identifier(agent_id, name="agent_id")
        task = revalidate(task, TaskContext, what="TaskContext")
        task_hash = task_context_hash(task)
        query = RetrievalQuery(
            request_id=f"starter_{task_hash[:16]}_{agent_id}"[:128],
            agent_id=agent_id,
            task_context=task,
            query_text=task_query_text(task),
            top_k=top_k,
            include_conditional=include_conditional,
        )
        with self._read(conn) as c:
            ranking = self._rank(c, task, query.query_text, include_conditional)
        response = self._response(query, ranking)

        below = [
            Exclusion(
                cand.record.lesson_id,
                cand.record.version,
                f"Scope-compatible but ranked below the top {query.top_k} "
                f"(combined relevance {cand.components.combined:.3f}).",
                "rank",
            )
            for cand in ranking.ranked[query.top_k :]
            if cand.components is not None
        ]
        excluded = [
            ExcludedLesson(lesson_id=item.lesson_id, version=item.version, reason=item.reason[:MEDIUM_TEXT])
            for item in [*ranking.exclusions, *below][:MAX_EXCLUDED_LESSONS]
        ]
        digest = hashlib.sha256(f"{task_hash}|{ranking.snapshot_version}".encode("ascii")).hexdigest()[:16]
        return StarterPack(
            pack_id=f"starter_pack_{agent_id}_{digest}"[:128],
            pack_version=1,
            agent_id=agent_id,
            task_context_hash=task_hash,
            lessons=response.results,
            excluded_lessons=excluded,
            onboarding_notes=self._onboarding_notes(response, ranking, query),
            generated_at=self._clock(),
            memory_snapshot_version=ranking.snapshot_version,
            memory_mode=ProviderMode.LIVE,
            is_simulated=False,
        )

    # ------------------------------------------------------------------ ranking
    def _rank(self, c: sqlite3.Connection, task: TaskContext, query_text: str, include_conditional: bool) -> Ranking:
        eligible = eligible_statuses(include_conditional)
        rows = c.execute(
            "SELECT l.lesson_id, l.current_version, l.memory_tier, v.version, v.lifecycle_status, v.rowid AS rid "
            "FROM lessons AS l JOIN lesson_versions AS v ON v.lesson_id = l.lesson_id "
            "ORDER BY l.lesson_id, v.version DESC"
        ).fetchall()
        by_lesson: dict[str, list[sqlite3.Row]] = {}
        for row in rows:
            by_lesson.setdefault(row["lesson_id"], []).append(row)

        exclusions: list[Exclusion] = []
        candidates: list[_Candidate] = []
        for lesson_id, versions in by_lesson.items():  # versions newest first
            chosen = next((v for v in versions if LessonLifecycleStatus(v["lifecycle_status"]) in eligible), None)
            if chosen is None:
                current = versions[0]
                status = LessonLifecycleStatus(current["lifecycle_status"])
                reason = f"lifecycle {status.value} is not eligible"
                if status is LessonLifecycleStatus.CONDITIONAL and not include_conditional:
                    reason += " (include_conditional is false)"
                exclusions.append(Exclusion(lesson_id, int(current["version"]), reason, "lifecycle"))
                continue
            record = self._lessons.get_lesson(lesson_id, int(chosen["version"]), conn=c)
            compatible, explanation = check_lesson_scope(record.draft, task)
            if not compatible:
                exclusions.append(Exclusion(lesson_id, record.version, explanation, "scope"))
                continue
            newer = [
                (int(v["version"]), LessonLifecycleStatus(v["lifecycle_status"]))
                for v in versions
                if int(v["version"]) > record.version
            ]
            candidates.append(
                _Candidate(
                    record=record,
                    rowid=int(chosen["rid"]),
                    memory_tier=MemoryTier(chosen["memory_tier"]),
                    explanation=explanation,
                    newer_versions=newer,
                    verification=(
                        find_verification_reference(c, record.verification_id) if record.verification_id else None
                    ),
                )
            )

        # Trust/freshness is informational only: it adds limitations, never changes ranking.
        if candidates:
            now = self._clock()
            for cand in candidates:
                cand.trust = assess_trust(
                    self._trust.gather_inputs(c, cand.record), now=now, policy=self._trust.policy
                )

        terms = query_terms(query_text)
        used_task_terms = False
        if not terms:
            terms = query_terms(task_query_text(task))
            used_task_terms = True
        rowids = [cand.rowid for cand in candidates]
        scores = bm25_scores(c, terms, rowids)
        coverage = term_coverage(c, terms, rowids)
        best = max(scores.values(), default=0.0)
        for cand in candidates:
            cand.bm25 = scores.get(cand.rowid, 0.0)
            cand.coverage = coverage.get(cand.rowid, 0.0)
            cand.matched = cand.rowid in scores
            if cand.matched:
                relative = cand.bm25 / best if best > 0 else 1.0
                semantic = 0.5 * cand.coverage + 0.5 * relative
            else:
                semantic = 0.0
            lifecycle = LIFECYCLE_FACTORS[cand.record.lifecycle_status]
            scope = 1.0  # only fully compatible lessons reach ranking
            cand.components = RelevanceComponents(
                semantic_similarity=_score(semantic),
                scope_compatibility=scope,
                lifecycle_factor=lifecycle,
                combined=_score(scope * lifecycle * (0.5 + 0.5 * semantic)),
            )
        candidates.sort(key=lambda cand: (-cand.components.combined, -cand.bm25, cand.record.lesson_id))
        return Ranking(
            ranked=candidates,
            exclusions=exclusions,
            total_considered=len(by_lesson),
            snapshot_version=self._snapshot_version(c),
            terms=terms,
            used_task_terms=used_task_terms,
        )

    @staticmethod
    def _snapshot_version(c: sqlite3.Connection) -> str:
        """Changes whenever memory changes: every write appends an audit event."""
        seq = c.execute("SELECT ifnull(max(event_seq), 0) FROM audit_events").fetchone()[0]
        lessons = c.execute("SELECT count(*) FROM lesson_versions").fetchone()[0]
        return f"sqlite-memory:schema{current_schema_version(c)}:event{seq}:versions{lessons}"

    # ------------------------------------------------------------------ shaping
    def _response(self, query: RetrievalQuery, ranking: Ranking) -> RetrievalResponse:
        results = [self._result(cand, rank, ranking) for rank, cand in enumerate(ranking.ranked[: query.top_k], 1)]
        reasons = [
            _short(f"{item.lesson_id} v{item.version}: {item.reason}")
            for item in ranking.exclusions[:MAX_EXCLUDED_REASONS]
        ]
        return RetrievalResponse(
            request_id=query.request_id,
            results=results,
            total_considered=ranking.total_considered,
            excluded_count=len(ranking.exclusions),
            excluded_reasons=reasons,
            memory_snapshot_version=ranking.snapshot_version,
            memory_mode=ProviderMode.LIVE,
            is_simulated=False,
            retrieved_at=self._clock(),
        )

    def _result(self, cand: _Candidate, rank: int, ranking: Ranking) -> RetrievalResult:
        record = cand.record
        explanation = cand.explanation if len(cand.explanation) >= 5 else "Scope is compatible."
        return RetrievalResult(
            lesson=LessonReference(
                lesson_id=record.lesson_id,
                version=record.version,
                title=record.draft.title,
                lifecycle_status=record.lifecycle_status,
                scope_match=ScopeMatchLevel.COMPATIBLE,
                verification_id=record.verification_id,
            ),
            lesson_draft=record.draft,
            rank=rank,
            relevance_components=cand.components,
            scope_match_explanation=explanation[:1000],
            limitations=self._limitations(cand, ranking),
            verification_reference=record.verification_id,
        )

    def _limitations(self, cand: _Candidate, ranking: Ranking) -> list[str]:
        record = cand.record
        notes: list[str] = trust_limitations(cand.trust)
        if not cand.matched:
            notes.append(
                "No query term matched this lesson's indexed text; it is included only because its scope is compatible."
            )
        if ranking.used_task_terms:
            notes.append("Query text had no searchable terms; lexical ranking used terms from the task context.")
        if record.lifecycle_status is LessonLifecycleStatus.CONDITIONAL:
            notes.append(
                "CONDITIONAL lesson: verification supported it only under conditions; "
                "check preconditions and avoid_when before applying."
            )
        for version, status in cand.newer_versions:
            notes.append(f"Newer version {version} is {status.value} and was not used; this result is version {record.version}.")
        if cand.memory_tier is MemoryTier.REFERENCE:
            notes.append("Reference-tier lesson imported from curated material, not learned from an agent run.")
        notes.append("Semantic similarity is lexical (SQLite FTS5/BM25 term matching), not embedding-based.")
        notes.extend(self._verification_notes(cand.verification))
        return [_short(note) for note in notes][:MAX_LIMITATIONS]

    @staticmethod
    def _verification_notes(ref: VerificationReference | None) -> list[str]:
        if ref is None:
            return []
        notes: list[str] = []
        if ref.is_simulated:
            notes.append(f"Verification {ref.verification_id} came from a simulated (FAKE) verifier.")
        try:
            limitations = json.loads(ref.report_json).get("limitations", [])
        except (ValueError, AttributeError):
            limitations = []
        notes.extend(f"Verifier limitation: {item}" for item in limitations if isinstance(item, str))
        return notes

    def _onboarding_notes(self, response: RetrievalResponse, ranking: Ranking, query: RetrievalQuery) -> list[str]:
        statuses = "VERIFIED or CONDITIONAL" if query.include_conditional else "VERIFIED"
        notes = [
            "LIVE collective memory: lessons ranked with SQLite FTS5/BM25 over shared and reference lessons.",
            f"Only {statuses} lessons whose scope is fully compatible with this task are included.",
        ]
        if response.results:
            notes.append(
                f"{len(response.results)} lesson(s) included; read each lesson's limitations and avoid_when "
                "before acting, and verify outcomes independently."
            )
        else:
            notes.append(
                "No compatible verified lesson was found for this task; reason about it independently."
            )
        if ranking.exclusions:
            notes.append(
                f"{len(ranking.exclusions)} lesson(s) were excluded for lifecycle or scope reasons; see excluded_lessons."
            )
        if len(ranking.ranked) > query.top_k:
            notes.append(f"{len(ranking.ranked) - query.top_k} compatible lesson(s) ranked below the top {query.top_k}.")
        return [_short(note) for note in notes][:MAX_LIMITATIONS]


__all__ = [
    "LIFECYCLE_FACTORS",
    "STARTER_PACK_TOP_K",
    "Exclusion",
    "Ranking",
    "RetrievalService",
    "eligible_statuses",
    "task_query_text",
    "trust_limitations",
]
