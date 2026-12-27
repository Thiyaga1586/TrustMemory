"""Read-only trust/freshness assessment of stored lessons.

Gathers inputs from the SQLite collective memory (lesson version, its APPLIED
verification reference, provenance, reference evidence, memory tier and outcome
history) inside one read snapshot and scores them with ``model.assess_trust``.
Nothing is written: assessments are recomputed on demand, so they always reflect
current evidence and the current clock.
"""

from __future__ import annotations

import sqlite3

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import ToolExecutionStatus
from backend.app.contracts.lessons import LessonRecord
from backend.app.contracts.verification import VerificationReport
from backend.app.memory.db import MemoryDatabase, from_db_timestamp
from backend.app.memory.enums import VerificationDisposition
from backend.app.memory.lifecycle.outcomes import OutcomeRepository
from backend.app.memory.repositories._base import (
    Clock,
    Page,
    RepositoryBase,
    load_model,
    page_of,
    require_identifier,
    require_limit,
    require_offset,
)
from backend.app.memory.repositories.lessons import LessonRepository
from backend.app.memory.repositories.verification_refs import find_verification_reference

from .model import (
    ClaimInput,
    OutcomeInput,
    TrustAssessment,
    TrustInputs,
    TrustPolicy,
    VerificationInput,
    assess_trust,
)

#: Largest trust page: each assessment loads a lesson, its verification and outcomes.
MAX_TRUST_PAGE = 100


class TrustService(RepositoryBase):
    def __init__(
        self,
        db: MemoryDatabase,
        *,
        policy: TrustPolicy | None = None,
        clock: Clock = utc_now,
        lessons: LessonRepository | None = None,
        outcomes: OutcomeRepository | None = None,
    ) -> None:
        super().__init__(db, clock=clock)
        self.policy = policy or TrustPolicy()
        self._lessons = lessons or LessonRepository(db, clock=clock)
        self._outcomes = outcomes or OutcomeRepository(db, clock=clock)

    def assess_lesson(
        self, lesson_id: str, version: int | None = None, *, conn: sqlite3.Connection | None = None
    ) -> TrustAssessment:
        """Assess one lesson version (the current version when ``version`` is None)."""
        lesson_id = require_identifier(lesson_id, name="lesson_id")
        with self._read(conn) as c:
            inputs = self.gather_inputs(c, self._lessons.get_lesson(lesson_id, version, conn=c))
        return assess_trust(inputs, now=self._clock(), policy=self.policy)

    def assess_all(self, *, conn: sqlite3.Connection | None = None) -> list[TrustAssessment]:
        """Assess the current version of every lesson, ordered by lesson_id."""
        now = self._clock()
        with self._read(conn) as c:
            ids = [row[0] for row in c.execute("SELECT lesson_id FROM lessons ORDER BY lesson_id")]
            inputs = [self.gather_inputs(c, self._lessons.get_lesson(lesson_id, conn=c)) for lesson_id in ids]
        return [assess_trust(item, now=now, policy=self.policy) for item in inputs]

    def assess_page(
        self, *, limit: int = 50, offset: int = 0, conn: sqlite3.Connection | None = None
    ) -> Page[TrustAssessment]:
        """Assess one page of current lessons, ordered by lesson_id (same order as ``assess_all``).

        Only ``limit + 1`` lesson ids are read, and only ``limit`` lessons are assessed.
        """
        limit = require_limit(limit, maximum=MAX_TRUST_PAGE)
        offset = require_offset(offset)
        now = self._clock()
        with self._read(conn) as c:
            ids = [
                row[0]
                for row in c.execute(
                    "SELECT lesson_id FROM lessons ORDER BY lesson_id LIMIT ? OFFSET ?", (limit + 1, offset)
                )
            ]
            inputs = [self.gather_inputs(c, self._lessons.get_lesson(lesson_id, conn=c)) for lesson_id in ids[:limit]]
        page = page_of(ids, limit=limit, offset=offset)
        return Page(
            items=[assess_trust(item, now=now, policy=self.policy) for item in inputs],
            limit=limit,
            offset=offset,
            has_more=page.has_more,
        )

    def gather_inputs(self, c: sqlite3.Connection, record: LessonRecord) -> TrustInputs:
        draft = record.draft
        recorded = {
            row["feedback_id"]: from_db_timestamp(row["recorded_at"])
            for row in c.execute("SELECT feedback_id, recorded_at FROM outcomes WHERE lesson_id = ?", (record.lesson_id,))
        }
        return TrustInputs(
            lesson_id=record.lesson_id,
            version=record.version,
            lifecycle_status=record.lifecycle_status,
            claims=[ClaimInput(claim.claim_id, claim.criticality) for claim in draft.claims],
            source_type=draft.provenance.source_type,
            reference_evidence_count=len(draft.reference_evidence),
            memory_tier=self._lessons.get_memory_tier(record.lesson_id, conn=c),
            version_created_at=record.created_at,
            verification=self._verification(c, record),
            outcomes=[
                OutcomeInput(
                    agent_id=item.agent_id,
                    outcome=item.outcome,
                    # An agent-supplied timestamp can never be newer than when memory received it.
                    created_at=min(item.created_at, recorded.get(item.feedback_id, item.created_at)),
                    same_version=item.lesson_version == record.version,
                )
                for item in self._outcomes.list_outcomes(record.lesson_id, conn=c)
                if item.lesson_version <= record.version  # later versions say nothing about this one
            ],
        )

    @staticmethod
    def _verification(c: sqlite3.Connection, record: LessonRecord) -> VerificationInput | None:
        """The APPLIED report bound to exactly this version; anything else is not evidence."""
        if not record.verification_id:
            return None
        ref = find_verification_reference(c, record.verification_id)
        if (
            ref is None
            or ref.disposition is not VerificationDisposition.APPLIED
            or ref.lesson_id != record.lesson_id
            or ref.lesson_version != record.version
        ):
            return None
        report = load_model(ref.report_json, VerificationReport, what="verification report")
        return VerificationInput(
            verification_id=report.verification_id,
            verdicts={item.claim_id: item.verdict for item in report.claim_assessments},
            is_simulated=report.is_simulated,
            completed_fixture_runs=sum(
                1 for run in report.fixture_runs if run.status is ToolExecutionStatus.COMPLETED
            ),
            created_at=report.created_at,
        )


__all__ = ["MAX_TRUST_PAGE", "TrustService"]
