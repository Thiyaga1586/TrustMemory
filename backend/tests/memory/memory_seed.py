"""Test helpers for Member 2 memory database tests.

``Seeder`` maps *validated* shared-contract objects (from Member 1's frozen JSON
fixtures) onto rows, proving the schema can hold real contract payloads. Test-only:
the production repository layer is built separately.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.app.contracts.experiences import ExperienceRecord
from backend.app.contracts.lessons import LessonRecord
from backend.app.contracts.provenance import Provenance
from backend.app.contracts.retrieval import OutcomeFeedback
from backend.app.contracts.verification import VerificationReport
from backend.app.memory.db import content_hash, to_db_timestamp, to_json

FIXTURES = Path(__file__).resolve().parents[2] / "app" / "contracts" / "fixtures" / "valid"


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def now_ts() -> str:
    return to_db_timestamp(datetime.now(timezone.utc))



class Seeder:
    """Insert contract objects as rows (test helper)."""

    def provenance(self, conn: sqlite3.Connection, prov: Provenance) -> str:
        digest = content_hash(prov)
        existing = conn.execute("SELECT provenance_id FROM provenance WHERE content_hash = ?", (digest,)).fetchone()
        if existing:
            return existing[0]
        provenance_id = f"prov_{digest[:24]}"
        conn.execute(
            """INSERT INTO provenance(provenance_id, source_agent_id, source_run_id, source_task_id, source_type,
                   source_reference, prompt_version, provider, model_id, execution_trace_reference,
                   source_created_at, content_hash, schema_version, recorded_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                provenance_id,
                prov.source_agent_id,
                prov.source_run_id,
                prov.source_task_id,
                prov.source_type.value,
                prov.source_reference,
                prov.prompt_version,
                prov.provider,
                prov.model_id,
                prov.execution_trace_reference,
                to_db_timestamp(prov.created_at),
                digest,
                prov.schema_version,
                now_ts(),
            ),
        )
        return provenance_id

    def episode(self, conn: sqlite3.Connection, exp: ExperienceRecord, **overrides: Any) -> None:
        env = exp.environment_scope
        row = {
            "experience_id": exp.experience_id,
            "agent_id": exp.agent_id,
            "run_id": exp.run_id,
            "task_id": exp.task_id,
            "summary": exp.summary,
            "observations_json": to_json(exp.observations),
            "failed_attempts_json": to_json(exp.failed_attempts),
            "successful_steps_json": to_json(exp.successful_steps),
            "database_engine": env.database_engine.value,
            "database_version": env.database_version,
            "workload_profile": env.workload_profile.value,
            "fixture_id": env.fixture_id,
            "query_template_id": env.query_template_id,
            "row_count_band": env.row_count_band.value,
            "table_ids_json": to_json(env.table_ids),
            "constraints_json": to_json(env.constraints),
            "provenance_id": self.provenance(conn, exp.provenance),
            "visibility": exp.visibility.value,
            "record_json": to_json(exp),
            "schema_version": exp.schema_version,
            "created_at": to_db_timestamp(exp.created_at),
            "recorded_at": now_ts(),
        }
        row.update(overrides)
        columns = ", ".join(row)
        conn.execute(f"INSERT INTO episodes({columns}) VALUES ({', '.join('?' for _ in row)})", tuple(row.values()))

    def lesson(
        self,
        conn: sqlite3.Connection,
        record: LessonRecord,
        *,
        tier: str = "SHARED",
        report: VerificationReport | None = None,
        lesson_id: str | None = None,
        version_overrides: dict[str, Any] | None = None,
    ) -> str:
        """Insert lesson + version + claims + evidence (+ verification ref) atomically.

        Caller must run inside a transaction so deferred FKs are checked at COMMIT.
        """
        lid = lesson_id or record.lesson_id
        draft = record.draft
        scope = draft.scope
        conn.execute(
            "INSERT INTO lessons(lesson_id, memory_tier, current_version, created_at, updated_at) VALUES (?,?,?,?,?)",
            (lid, tier, record.version, to_db_timestamp(record.created_at), to_db_timestamp(record.updated_at)),
        )
        version_row = {
            "lesson_id": lid,
            "version": record.version,
            "lifecycle_status": record.lifecycle_status.value,
            "title": draft.title,
            "description": draft.description,
            "fault_type": draft.fault_type.value,
            "database_engine": scope.database_engine.value,
            "minimum_database_version": scope.minimum_database_version,
            "maximum_database_version": scope.maximum_database_version,
            "workload_profile": scope.workload_profile.value,
            "query_pattern": scope.query_pattern,
            "table_size_band": scope.table_size_band.value,
            "action_id": draft.action.action_id.value,
            "action_fixture_id": draft.action.fixture_id,
            "action_database_engine": draft.action.database_engine.value,
            "draft_json": to_json(draft),
            "content_hash": content_hash(draft),
            "provenance_id": self.provenance(conn, draft.provenance),
            "idempotency_key": record.idempotency_key if lesson_id is None else None,
            "verification_id": record.verification_id,
            "verification_policy_version": record.verification_policy_version,
            "schema_version": record.schema_version,
            "created_at": to_db_timestamp(record.created_at),
            "updated_at": to_db_timestamp(record.updated_at),
        }
        version_row.update(version_overrides or {})
        columns = ", ".join(version_row)
        conn.execute(
            f"INSERT INTO lesson_versions({columns}) VALUES ({', '.join('?' for _ in version_row)})",
            tuple(version_row.values()),
        )
        for ordinal, claim in enumerate(draft.claims):
            conn.execute(
                """INSERT INTO lesson_claims(lesson_id, version, claim_id, ordinal, statement, claim_type, criticality,
                       expected_observation, required_fixture_conditions_json, required_evidence_types_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    lid,
                    record.version,
                    claim.claim_id,
                    ordinal,
                    claim.statement,
                    claim.claim_type.value,
                    claim.criticality.value,
                    claim.expected_observation,
                    to_json(claim.required_fixture_conditions),
                    to_json([item.value for item in claim.required_evidence_types]),
                ),
            )
        for evidence in draft.reference_evidence:
            conn.execute(
                """INSERT INTO lesson_reference_evidence(lesson_id, version, evidence_id, evidence_type, reference,
                       description) VALUES (?,?,?,?,?,?)""",
                (lid, record.version, evidence.evidence_id, evidence.evidence_type.value, evidence.reference,
                 evidence.description),
            )
        if report is not None:
            self.verification(conn, report, applied_status=record.lifecycle_status.value, lesson_id=lid)
        return lid

    def verification(
        self,
        conn: sqlite3.Connection,
        report: VerificationReport,
        *,
        applied_status: str | None,
        disposition: str = "APPLIED",
        lesson_id: str | None = None,
        **overrides: Any,
    ) -> None:
        verdicts = [item.verdict.value for item in report.claim_assessments]
        row = {
            "verification_id": report.verification_id,
            "lesson_id": lesson_id or report.lesson_id,
            "lesson_version": report.lesson_version,
            "policy_version": report.policy_version,
            "verifier_version": report.verifier_version,
            "recommended_status": report.recommendation.recommended_status.value,
            "disposition": disposition,
            "applied_status": applied_status,
            "verifier_mode": report.verifier_mode.value,
            "is_simulated": int(report.is_simulated),
            "supported_count": verdicts.count("SUPPORTED"),
            "contradicted_count": verdicts.count("CONTRADICTED"),
            "insufficient_count": verdicts.count("INSUFFICIENT_EVIDENCE"),
            "report_json": to_json(report),
            "report_created_at": to_db_timestamp(report.created_at),
            "received_at": now_ts(),
        }
        row.update(overrides)
        columns = ", ".join(row)
        conn.execute(
            f"INSERT INTO verification_references({columns}) VALUES ({', '.join('?' for _ in row)})",
            tuple(row.values()),
        )

    def outcome(self, conn: sqlite3.Connection, feedback: OutcomeFeedback, **overrides: Any) -> None:
        row = {
            "feedback_id": feedback.feedback_id,
            "agent_id": feedback.agent_id,
            "run_id": feedback.run_id,
            "lesson_id": feedback.lesson_id,
            "lesson_version": feedback.lesson_version,
            "outcome": feedback.outcome.value,
            "metrics_json": to_json(feedback.metrics),
            "reason": feedback.reason,
            "scope_json": to_json(feedback.scope),
            "record_json": to_json(feedback),
            "schema_version": feedback.schema_version,
            "created_at": to_db_timestamp(feedback.created_at),
            "recorded_at": now_ts(),
        }
        row.update(overrides)
        columns = ", ".join(row)
        conn.execute(f"INSERT INTO outcomes({columns}) VALUES ({', '.join('?' for _ in row)})", tuple(row.values()))

    def conflict(self, conn: sqlite3.Connection, **values: Any) -> str:
        ts = now_ts()
        row = {
            "conflict_id": f"conflict_{uuid.uuid4().hex[:16]}",
            "lesson_id": "lesson_candidate_001",
            "lesson_version": 1,
            "other_lesson_id": "lesson_other_001",
            "other_lesson_version": 1,
            "conflict_type": "CONTRADICTORY_ACTIONS",
            "status": "OPEN",
            "severity": "HIGH",
            "description": "Two lessons recommend different actions for the same scope.",
            "evidence_json": "{}",
            "detected_by": "member2_conflict_detector",
            "detected_at": ts,
            "updated_at": ts,
        }
        row.update(values)
        columns = ", ".join(row)
        conn.execute(f"INSERT INTO conflicts({columns}) VALUES ({', '.join('?' for _ in row)})", tuple(row.values()))
        return row["conflict_id"]

    def audit(self, conn: sqlite3.Connection, **values: Any) -> str:
        row = {
            "event_id": f"evt_{uuid.uuid4().hex}",
            "event_type": "CANDIDATE_PUBLISHED",
            "entity_type": "LESSON",
            "entity_id": "lesson_candidate_001",
            "lesson_id": "lesson_candidate_001",
            "lesson_version": 1,
            "from_status": None,
            "to_status": "CANDIDATE",
            "actor": "member2_memory_service",
            "reason": "candidate admitted",
            "details_json": "{}",
            "correlation_id": None,
            "occurred_at": now_ts(),
        }
        row.update(values)
        columns = ", ".join(row)
        conn.execute(f"INSERT INTO audit_events({columns}) VALUES ({', '.join('?' for _ in row)})", tuple(row.values()))
        return row["event_id"]


# ------------------------------------------------ verification report helper
from backend.app.contracts.enums import ClaimVerdict, LifecycleRecommendation, ProviderMode  # noqa: E402
from backend.app.contracts.verification import VerificationReport  # noqa: E402


def make_report(
    record: LessonRecord,
    *,
    verification_id: str = "ver_test_001",
    version: int | None = None,
    policy: str = "verification-policy-2026.1",
    recommendation: LifecycleRecommendation = LifecycleRecommendation.VERIFIED,
    verdicts: dict[str, ClaimVerdict] | None = None,
    claim_ids: list[str] | None = None,
    live: bool = False,
    lesson_id: str | None = None,
) -> VerificationReport:
    """Contract-valid report derived from the frozen fixture, bound to ``record``."""
    data: dict[str, Any] = load_fixture("verification_report")
    template = data["claim_assessments"][0]
    ids = claim_ids if claim_ids is not None else [c.claim_id for c in record.draft.claims]
    verdicts = verdicts or {}
    data["claim_assessments"] = [
        {
            **template,
            "assessment_id": f"assess_{verification_id}_{i}",
            "claim_id": cid,
            "verdict": verdicts.get(cid, ClaimVerdict.SUPPORTED).value,
            "evidence_ids": [f"ev_{verification_id}_{i}"],
        }
        for i, cid in enumerate(ids)
    ]
    data.update(
        verification_id=verification_id,
        lesson_id=lesson_id or record.lesson_id,
        lesson_version=version if version is not None else record.version,
        policy_version=policy,
    )
    data["recommendation"]["recommended_status"] = recommendation.value
    if live:
        data.update(verifier_mode=ProviderMode.LIVE.value, is_simulated=False)
        data["limitations"] = []
    return VerificationReport.model_validate(data)
