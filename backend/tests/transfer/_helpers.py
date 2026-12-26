"""Deterministic test-boundary fixtures for transfer, sidecar, routing and binding tests.

IMPORTANT: These helpers exist ONLY for tests whose purpose is contract evaluation,
sidecar failure recovery, HTTP routing/auth, concurrency, or context binding — NOT
wall-clock SQLite performance measurement. Real timing-based verification remains
exercised separately in ``backend/tests/verification/``, ``backend/tests/evaluation/``,
``test_mode2_positive_cold_beta_transfer_via_gate_and_write_heavy_abstain``, and
``scripts/evidence_bounded_demo.py``.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import (
    ClaimVerdict,
    LifecycleRecommendation,
    ProviderMode,
    ToolExecutionStatus,
)
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.verification import (
    ClaimAssessment,
    FixtureRun,
    VerdictRecommendation,
    VerificationReport,
)
from backend.app.verification.fixtures import get_fixture

POLICY = "verification-policy-2026.1"


def make_verified_lesson(
    memory: Any,
    draft: LessonDraft,
    idempotency_key: str,
    *,
    policy_version: str = POLICY,
    performance_improved: bool = True,
    performance_conclusive: bool = True,
    write_overhead_ratio: float = 1.25,
    speedup: float = 4.5,
) -> tuple[LessonRecord, VerificationReport, list[dict[str, Any]]]:
    """Publish and admit a deterministic ``VERIFIED`` lesson without host timing jitter."""
    cand = memory.publish_candidate(draft, idempotency_key)
    now = utc_now()
    ver_id = f"ver_det_{uuid.uuid4().hex[:20]}"
    fix_run_id = f"fixrun_{uuid.uuid4().hex[:16]}"
    ev_id = f"ev_det_{uuid.uuid4().hex[:16]}"
    fixture = get_fixture(draft.action.fixture_id)

    assessments = [
        ClaimAssessment(
            assessment_id=f"asmt_{uuid.uuid4().hex[:12]}",
            claim_id=claim.claim_id,
            verdict=ClaimVerdict.SUPPORTED,
            rationale="Deterministic fixture evidence supports claim for boundary/recovery test.",
            evidence_ids=[ev_id],
        )
        for claim in cand.draft.claims
    ]
    report = VerificationReport(
        verification_id=ver_id,
        lesson_id=cand.lesson_id,
        lesson_version=cand.version,
        verifier_version="deterministic-test-fixture-1.0.0",
        policy_version=policy_version,
        fixture_runs=[
            FixtureRun(
                fixture_run_id=fix_run_id,
                fixture_id=fixture.fixture_id,
                status=ToolExecutionStatus.COMPLETED,
                simulated=False,
                started_at=now,
                completed_at=now,
                notes="Deterministic test fixture (no wall-clock benchmark claim).",
            )
        ],
        claim_assessments=assessments,
        recommendation=VerdictRecommendation(
            recommended_status=LifecycleRecommendation.VERIFIED,
            rationale="All claims supported by deterministic test fixture evidence.",
        ),
        verifier_mode=ProviderMode.LIVE,
        is_simulated=False,
        created_at=now,
    )
    lesson = memory.apply_verification_report(report)
    evidence_rows = [
        {
            "record": {
                "evidence_id": ev_id,
                "evidence_type": "SANDBOX_RUN",
                "verification_id": ver_id,
            },
            "payload": {
                "fixture": {
                    "fixture_id": fixture.fixture_id,
                    "sqlite_version": sqlite3.sqlite_version,
                    "checksum": fixture.checksum,
                    "profile": fixture.profile,
                    "table_ids": [getattr(draft.action, "table_id", "orders")],
                },
                "baseline": {"median_ms": 2.0, "samples_ms": [2.0] * 15, "plan": ["SCAN orders"], "row_count": 12},
                "candidate": {"median_ms": 2.0 / speedup if speedup else 2.0, "plan": ["SEARCH orders USING INDEX idx_c"], "row_count": 12},
                "metrics": {
                    "correct": 1,
                    "performance_conclusive": int(performance_conclusive),
                    "improved": int(performance_improved),
                    "plan_changed": 1,
                    "stats_changed": 0,
                    "write_overhead_ratio": write_overhead_ratio,
                },
            },
        }
    ]
    return lesson, report, evidence_rows
