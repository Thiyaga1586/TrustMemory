"""Verification references: stored copies of Member 3's ``VerificationReport`` outputs.

Collective memory never *performs* verification. It records which report was received,
what it recommended, and what memory decided to do with it (``disposition``).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from backend.app.contracts.enums import ClaimVerdict, LessonLifecycleStatus, LifecycleRecommendation
from backend.app.contracts.verification import VerificationReport
from backend.app.memory.db import from_db_timestamp, to_db_timestamp, to_json
from backend.app.memory.enums import VerificationDisposition


@dataclass(frozen=True)
class VerificationReference:
    verification_id: str
    lesson_id: str
    lesson_version: int
    policy_version: str
    recommended_status: LifecycleRecommendation
    disposition: VerificationDisposition
    applied_status: LessonLifecycleStatus | None
    is_simulated: bool
    report_json: str
    received_at: datetime


def insert_verification_reference(
    c: sqlite3.Connection,
    report: VerificationReport,
    *,
    disposition: VerificationDisposition,
    applied_status: LessonLifecycleStatus | None,
    received_at: datetime,
) -> None:
    verdicts = [item.verdict for item in report.claim_assessments]
    c.execute(
        """
        INSERT INTO verification_references(
            verification_id, lesson_id, lesson_version, policy_version, verifier_version, recommended_status,
            disposition, applied_status, verifier_mode, is_simulated, supported_count, contradicted_count,
            insufficient_count, report_json, report_created_at, received_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            report.verification_id,
            report.lesson_id,
            report.lesson_version,
            report.policy_version,
            report.verifier_version,
            report.recommendation.recommended_status.value,
            VerificationDisposition(disposition).value,
            applied_status.value if applied_status is not None else None,
            report.verifier_mode.value,
            int(report.is_simulated),
            verdicts.count(ClaimVerdict.SUPPORTED),
            verdicts.count(ClaimVerdict.CONTRADICTED),
            verdicts.count(ClaimVerdict.INSUFFICIENT_EVIDENCE),
            to_json(report),
            to_db_timestamp(report.created_at),
            to_db_timestamp(received_at),
        ),
    )


def find_verification_reference(c: sqlite3.Connection, verification_id: str) -> VerificationReference | None:
    row = c.execute(
        "SELECT * FROM verification_references WHERE verification_id = ?", (verification_id,)
    ).fetchone()
    if row is None:
        return None
    return VerificationReference(
        verification_id=row["verification_id"],
        lesson_id=row["lesson_id"],
        lesson_version=int(row["lesson_version"]),
        policy_version=row["policy_version"],
        recommended_status=LifecycleRecommendation(row["recommended_status"]),
        disposition=VerificationDisposition(row["disposition"]),
        applied_status=LessonLifecycleStatus(row["applied_status"]) if row["applied_status"] else None,
        is_simulated=bool(row["is_simulated"]),
        report_json=row["report_json"],
        received_at=from_db_timestamp(row["received_at"]),
    )


__all__ = ["VerificationReference", "find_verification_reference", "insert_verification_reference"]
