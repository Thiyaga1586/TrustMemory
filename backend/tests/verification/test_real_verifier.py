import json
from pathlib import Path

import pytest

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import (
    ClaimVerdict,
    LessonLifecycleStatus,
    LifecycleRecommendation,
    WorkloadProfile,
)
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.verification.evidence import EvidenceStore
from backend.app.verification.fixtures import QUERY_ID, get_fixture
from backend.app.verification.service import RealVerifier, _canonical_task

POLICY = "verification-policy-2026.1"
ORDER = "fixture_sqlite_orders_v1"


def candidate(fixture_id=ORDER, *, columns=None, claim_overrides=None):
    path = Path(__file__).parents[2] / "app/contracts/fixtures/valid/lesson_draft.json"
    data = json.loads(path.read_text())
    fixture = get_fixture(fixture_id)
    data.update(
        title="SQLite registered fixture experiment",
        description="Test a typed remediation on this fixture.",
        fault_type=fixture.fault.value,
        preconditions=[],
        avoid_when=[],
        reference_evidence=[],
    )
    data["scope"] = {
        "database_engine": "SQLITE",
        "fault_type": fixture.fault.value,
        "workload_profile": fixture.workload.value,
        "query_pattern": QUERY_ID,
        "table_size_band": fixture.row_count_band.value,
    }
    data["action"].update(
        fixture_id=fixture_id, database_engine="SQLITE", column_ids=columns or ["customer_id"]
    )
    claims = [
        {
            "claim_id": "performance",
            "statement": "The action improves the measured objective in the registered fixture.",
            "claim_type": "PERFORMANCE",
            "criticality": "CRITICAL",
            "expected_observation": "objective improves",
            "required_evidence_types": ["SANDBOX_RUN"],
        },
        {
            "claim_id": "correctness",
            "statement": "The action preserves correct results in the registered fixture.",
            "claim_type": "CORRECTNESS",
            "criticality": "CRITICAL",
            "expected_observation": "result correctness",
            "required_evidence_types": ["SANDBOX_RUN"],
        },
    ]
    if claim_overrides:
        claims[0].update(claim_overrides)
    data["claims"] = claims
    draft = LessonDraft.model_validate(data)
    now = utc_now()
    return LessonRecord(
        lesson_id="lesson_real",
        version=1,
        lifecycle_status=LessonLifecycleStatus.CANDIDATE,
        draft=draft,
        created_at=now,
        updated_at=now,
    )


def test_real_verifier_persists_target_and_holdout(tmp_path):
    path = tmp_path / "evidence.sqlite3"
    verifier = RealVerifier(evidence_path=path)
    report = verifier.verify_lesson(candidate(), POLICY)
    assert report.recommendation.recommended_status == LifecycleRecommendation.VERIFIED
    assert len(report.fixture_runs) == 2
    assert not report.is_simulated
    reopened = EvidenceStore(path)
    assert reopened.get_report(report.verification_id) == report
    for assessment in report.claim_assessments:
        assert assessment.verdict == ClaimVerdict.SUPPORTED
        for evidence_id in assessment.evidence_ids:
            record = reopened.get_evidence(evidence_id)
            assert record["payload"]["fixture"]["checksum"]
            assert record["payload"]["metrics"]["correct"] == 1


def test_ambiguous_and_wrong_claims(tmp_path):
    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db")
    report = verifier.verify_lesson(
        candidate(claim_overrides={"statement": "This always improves every database query."}), POLICY
    )
    assert report.claim_assessments[0].verdict == ClaimVerdict.INSUFFICIENT_EVIDENCE
    assert report.recommendation.recommended_status == LifecycleRecommendation.NEEDS_REVIEW
    wrong = verifier.verify_lesson(candidate(columns=["amount"]), POLICY)
    assert wrong.recommendation.recommended_status != LifecycleRecommendation.VERIFIED


def test_runbook_registry_and_evidence(tmp_path):
    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db")
    lesson = candidate()
    task = _canonical_task(lesson.draft, ORDER)
    index = next(ref for ref in verifier.runbooks.list() if ref.runbook_id.endswith("index"))
    result = verifier.verify_with_runbook(task, lesson, index)
    assert result.report
    assert len(result.report.fixture_runs) == 2
    assert result.comparisons[0].comparison == ClaimVerdict.INSUFFICIENT_EVIDENCE
    for comparison in result.comparisons:
        for evidence_id in comparison.evidence_ids:
            assert verifier.store.get_evidence(evidence_id)["record"]["source"] == "RUNBOOK"
    with pytest.raises(Exception, match="registered"):
        verifier.verify_with_runbook(task, None, index.model_copy(update={"content_hash": "0" * 64}))
    assert verifier.verify_with_runbook(task, None, index).report is None


def test_store_rejects_unresolved_references(tmp_path):
    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db")
    report = verifier.verify_lesson(candidate(), POLICY)
    copied = report.model_copy(update={"verification_id": "other_report"})
    with pytest.raises(ValueError, match="missing evidence"):
        verifier.store.save(copied, [])
    assert verifier.store.get_report("other_report") is None


@pytest.mark.parametrize(
    ("fixture_id", "replacement"),
    [
        ("fixture_sqlite_analyze_v1", {"action_id": "analyze_table", "table_id": "orders"}),
        (
            "fixture_sqlite_lock_v1",
            {
                "action_id": "retry_with_backoff",
                "max_attempts": 5,
                "initial_delay_ms": 20,
                "maximum_delay_ms": 100,
                "deadline_ms": 1000,
            },
        ),
        (
            "fixture_sqlite_cache_v1",
            {"action_id": "cache_read_query", "query_template_id": QUERY_ID, "ttl_seconds": 30},
        ),
    ],
)
def test_all_action_families_verify(fixture_id, replacement, tmp_path):
    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db")
    lesson = candidate(fixture_id)
    draft = lesson.draft.model_dump(mode="json")
    draft["action"] = {"fixture_id": fixture_id, "database_engine": "SQLITE", **replacement}
    lesson = lesson.model_copy(update={"draft": LessonDraft.model_validate(draft)})
    result = verifier.verify_lesson(lesson, POLICY)
    assert len(result.fixture_runs) == 2
    assert all(
        verifier.store.get_evidence(ev_id) is not None
        for assessment in result.claim_assessments
        for ev_id in assessment.evidence_ids
    )
    if replacement["action_id"] == "analyze_table":
        # candidate() asserts a PERFORMANCE improvement claim. On SQLite versions where
        # ANALYZE refreshes sqlite_stat1 without changing the plan, improved=0 is conclusive
        # and the performance claim MUST be contradicted/quarantined rather than verified.
        perf = next(a for a in result.claim_assessments if a.claim_id == "performance")
        if perf.verdict is ClaimVerdict.SUPPORTED:
            assert result.recommendation.recommended_status == LifecycleRecommendation.VERIFIED
        else:
            assert perf.verdict in (ClaimVerdict.CONTRADICTED, ClaimVerdict.INSUFFICIENT_EVIDENCE)
            assert result.recommendation.recommended_status in (
                LifecycleRecommendation.QUARANTINED,
                LifecycleRecommendation.NEEDS_REVIEW,
            )
    else:
        assert result.recommendation.recommended_status == LifecycleRecommendation.VERIFIED


def test_analyze_correctness_only_vs_performance_claim(tmp_path):
    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db")
    base = candidate("fixture_sqlite_analyze_v1")
    correctness_only_draft = base.draft.model_copy(
        update={
            "action": base.draft.action.model_copy()
            if base.draft.action.action_id.value == "analyze_table"
            else LessonDraft.model_validate(
                {
                    **base.draft.model_dump(mode="json"),
                    "action": {
                        "action_id": "analyze_table",
                        "fixture_id": "fixture_sqlite_analyze_v1",
                        "database_engine": "SQLITE",
                        "table_id": "orders",
                    },
                }
            ).action,
            "claims": [
                LessonDraft.model_validate(
                    {
                        **base.draft.model_dump(mode="json"),
                        "action": {
                            "action_id": "analyze_table",
                            "fixture_id": "fixture_sqlite_analyze_v1",
                            "database_engine": "SQLITE",
                            "table_id": "orders",
                        },
                        "claims": [
                            {
                                "claim_id": "correctness_only",
                                "statement": "The action preserves correct results in the registered fixture.",
                                "claim_type": "CORRECTNESS",
                                "criticality": "CRITICAL",
                                "expected_observation": "result correctness",
                                "required_evidence_types": ["SANDBOX_RUN"],
                            }
                        ],
                    }
                ).claims[0]
            ],
        }
    )
    corr_report = verifier.verify_lesson(
        base.model_copy(update={"lesson_id": "lesson_analyze_corr", "draft": correctness_only_draft}), POLICY
    )
    assert corr_report.claim_assessments[0].verdict is ClaimVerdict.SUPPORTED
    # Correctness alone does not bypass the registered objective requirement.
    ev_rows = verifier.store.list_evidence(corr_report.verification_id)
    assert ev_rows
    all_improved = all(
        row["payload"].get("metrics", {}).get("improved") == 1
        for row in ev_rows
        if row["record"]["evidence_type"] == "SANDBOX_RUN"
    )
    if all_improved:
        assert corr_report.recommendation.recommended_status is LifecycleRecommendation.VERIFIED
    else:
        assert corr_report.recommendation.recommended_status is LifecycleRecommendation.NEEDS_REVIEW
        assert any(
            row["payload"].get("metrics", {}).get("stats_changed") == 1
            and row["payload"].get("metrics", {}).get("correct") == 1
            for row in ev_rows
            if row["record"]["evidence_type"] == "SANDBOX_RUN"
        )


def test_policy_and_scope_fail_closed(tmp_path):
    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db")
    lesson = candidate()
    with pytest.raises(Exception, match="policy"):
        verifier.verify_lesson(lesson, "unknown-policy")
    changed_scope = lesson.draft.scope.model_copy(update={"workload_profile": WorkloadProfile.WRITE_HEAVY})
    changed_draft = lesson.draft.model_copy(update={"scope": changed_scope})
    invalid = verifier.verify_lesson(lesson.model_copy(update={"draft": changed_draft}), POLICY)
    assert invalid.recommendation.recommended_status == LifecycleRecommendation.NEEDS_REVIEW
    assert not invalid.fixture_runs


def test_explicit_opposite_claims_are_contradicted(tmp_path):
    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db")
    lesson = candidate(
        claim_overrides={
            "statement": "The action worsens the measured objective in the registered fixture.",
            "expected_observation": "objective worsens",
        }
    )
    report = verifier.verify_lesson(lesson, POLICY)
    assert report.claim_assessments[0].verdict == ClaimVerdict.CONTRADICTED
    assert report.recommendation.recommended_status == LifecycleRecommendation.QUARANTINED


def test_api_report_evidence_and_role_gates(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient

    from backend.app.api.dependencies import get_container
    from backend.app.api.routes.verification import router
    from backend.app.core.errors import TrustMemoryError
    from backend.app.memory.api.security import MemoryApiSecurity

    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db")
    report = verifier.verify_lesson(candidate(), POLICY)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_container] = lambda: SimpleNamespace(verifier=verifier)
    auditor_token = "local-auditor-test-token-000000001"
    agent_token = "local-agent-test-token-00000000001"
    app.state.memory_security = MemoryApiSecurity.build(
        keys=[
            {"principal": "auditor", "roles": ["auditor"], "token": auditor_token},
            {"principal": "agent_alpha", "roles": ["agent"], "agent_id": "agent_alpha", "token": agent_token},
        ]
    )

    @app.exception_handler(TrustMemoryError)
    async def errors(request, exc):
        return JSONResponse({"error": exc.message}, status_code=exc.http_status)

    base = "/api/v1/verification"
    assert TestClient(app).get(f"{base}/{report.verification_id}").status_code == 401
    client = TestClient(app, headers={"Authorization": f"Bearer {auditor_token}"})
    assert client.get(f"{base}/{report.verification_id}").json()["verification_id"] == report.verification_id
    assert client.get(f"{base}/{report.verification_id}/evidence").status_code == 200
    assert client.get(f"{base}/runbooks").status_code == 200
    assert client.get(f"{base}/missing").status_code == 404
    assert client.get(f"{base}/evidence/missing").status_code == 404
    assert (
        client.get(
            f"{base}/{report.verification_id}", headers={"Authorization": f"Bearer {agent_token}"}
        ).status_code
        == 403
    )


def test_correctness_only_cannot_admit_ineffective_remediation(tmp_path):
    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db")
    lesson = candidate(columns=["amount"])
    draft = lesson.draft.model_copy(update={"claims": [lesson.draft.claims[1]]})
    report = verifier.verify_lesson(lesson.model_copy(update={"draft": draft}), POLICY)
    assert report.claim_assessments[0].verdict == ClaimVerdict.SUPPORTED
    assert report.recommendation.recommended_status != LifecycleRecommendation.VERIFIED


def test_informational_claim_cannot_bypass_required_evidence(tmp_path):
    from backend.app.contracts.enums import ClaimCriticality

    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db")
    lesson = candidate()
    malicious = lesson.draft.claims[0].model_copy(
        update={
            "claim_id": "unknown",
            "statement": "All production databases become immune to downtime.",
            "criticality": ClaimCriticality.INFORMATIONAL,
        }
    )
    draft = lesson.draft.model_copy(update={"claims": [*lesson.draft.claims, malicious]})
    report = verifier.verify_lesson(lesson.model_copy(update={"draft": draft}), POLICY)
    assert report.claim_assessments[-1].verdict == ClaimVerdict.INSUFFICIENT_EVIDENCE
    assert report.recommendation.recommended_status == LifecycleRecommendation.NEEDS_REVIEW


def test_scope_wrong_query_table_and_avoid_polarity(tmp_path):
    from backend.app.domain.scope import check_lesson_scope

    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db")
    lesson = candidate()
    task = _canonical_task(lesson.draft, ORDER)
    assert check_lesson_scope(lesson.draft, task)[0]
    assert not check_lesson_scope(
        lesson.draft, task.model_copy(update={"query_template_id": "query_template_other"})
    )[0]
    assert not check_lesson_scope(lesson.draft, task.model_copy(update={"table_ids": ["unrelated_table"]}))[0]
    wrong_query = lesson.draft.scope.model_copy(update={"query_pattern": "query_template_other"})
    report = verifier.verify_lesson(
        lesson.model_copy(update={"draft": lesson.draft.model_copy(update={"scope": wrong_query})}), POLICY
    )
    assert report.recommendation.recommended_status == LifecycleRecommendation.NEEDS_REVIEW
    assert not report.fixture_runs
    avoid = [f"fixture {ORDER} is available"]
    bad = lesson.draft.model_copy(update={"avoid_when": avoid})
    assert not check_lesson_scope(bad, task)[0]
    result = verifier.verify_lesson(lesson.model_copy(update={"draft": bad}), POLICY)
    assert result.recommendation.recommended_status == LifecycleRecommendation.NEEDS_REVIEW
    assert not result.fixture_runs


def test_holdout_harness_failure_retains_target_diagnostics(tmp_path):
    from backend.app.verification.sandbox import Sandbox

    class InterruptedHoldout(Sandbox):
        def experiment(self, action, fixture_id=None, task=None):
            if "holdout" in fixture_id:
                raise TimeoutError("internal details")
            return super().experiment(action, fixture_id, task)

    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db", sandbox=InterruptedHoldout())
    report = verifier.verify_lesson(candidate(), POLICY)
    assert report.recommendation.recommended_status == LifecycleRecommendation.NEEDS_REVIEW
    assert [run.status.value for run in report.fixture_runs] == ["COMPLETED", "TIMEOUT"]
    evidence = verifier.store.list_evidence(report.verification_id)
    assert any(item["payload"].get("harness_error") == "TimeoutError" for item in evidence)
    assert any(item["payload"].get("baseline") for item in evidence)
    assert "internal details" not in str(evidence)


def test_inconclusive_timing_does_not_become_contradiction(tmp_path):
    from backend.app.verification.sandbox import Sandbox

    class NoisyHarness(Sandbox):
        def experiment(self, action, fixture_id=None, task=None):
            result = super().experiment(action, fixture_id, task)
            result["metrics"]["improved"] = 0
            result["metrics"]["performance_conclusive"] = 0
            return result

    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db", sandbox=NoisyHarness())
    report = verifier.verify_lesson(candidate(), POLICY)
    assert report.claim_assessments[0].verdict == ClaimVerdict.INSUFFICIENT_EVIDENCE
    assert report.recommendation.recommended_status == LifecycleRecommendation.NEEDS_REVIEW


def test_inconsistent_harness_binding_fails_closed(tmp_path):
    from backend.app.verification.sandbox import Sandbox

    class WrongFixtureHarness(Sandbox):
        def experiment(self, action, fixture_id=None, task=None):
            result = super().experiment(action, fixture_id, task)
            result["fixture"]["checksum"] = "tampered"
            return result

    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db", sandbox=WrongFixtureHarness())
    report = verifier.verify_lesson(candidate(), POLICY)
    assert report.recommendation.recommended_status == LifecycleRecommendation.NEEDS_REVIEW
    assert all(item.verdict == ClaimVerdict.INSUFFICIENT_EVIDENCE for item in report.claim_assessments)


def test_concurrent_report_persistence_and_reference_isolation(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    db_path = tmp_path / "shared.sqlite3"
    EvidenceStore(db_path)

    def run(index):
        verifier = RealVerifier(evidence_path=db_path)
        lesson = candidate().model_copy(update={"lesson_id": f"lesson_concurrent_{index}"})
        return verifier.verify_lesson(lesson, POLICY)

    with ThreadPoolExecutor(max_workers=4) as pool:
        reports = list(pool.map(run, range(8)))
    reopened = EvidenceStore(db_path)
    assert len({report.verification_id for report in reports}) == len(reports)
    for report in reports:
        assert reopened.get_report(report.verification_id) == report
        for assessment in report.claim_assessments:
            for ref in assessment.evidence_ids:
                assert reopened.get_evidence(ref)["record"]["lesson_id"] == report.lesson_id


def test_evidence_must_reference_its_own_claim_and_fixture(tmp_path):
    from backend.app.contracts.verification import EvidenceRecord

    verifier = RealVerifier(evidence_path=tmp_path / "source.db")
    report = verifier.verify_lesson(candidate(), POLICY)
    source = verifier.store.list_evidence(report.verification_id)
    records = [(EvidenceRecord.model_validate(item["record"]), item["payload"]) for item in source]
    assessment = report.claim_assessments[0]
    index = next(i for i, pair in enumerate(records) if pair[0].evidence_id in assessment.evidence_ids)
    record, payload = records[index]
    records[index] = (record.model_copy(update={"claim_id": report.claim_assessments[1].claim_id}), payload)
    destination = EvidenceStore(tmp_path / "destination.db")
    with pytest.raises(ValueError, match="different claim"):
        destination.save(report, records)
    assert destination.get_report(report.verification_id) is None
    records[index] = (record.model_copy(update={"fixture_run_id": "unregistered_run"}), payload)
    with pytest.raises(ValueError, match="unknown fixture run"):
        destination.save(report, records)
    assert destination.get_report(report.verification_id) is None


def test_runbook_rejects_unknown_task_and_irrelevant_reference_needs_review(tmp_path):
    verifier = RealVerifier(evidence_path=tmp_path / "evidence.db")
    lesson = candidate()
    task = _canonical_task(lesson.draft, ORDER)
    references = {ref.runbook_id: ref for ref in verifier.runbooks.list()}
    irrelevant = verifier.verify_with_runbook(task, lesson, references["runbook_sqlite_cache"])
    assert irrelevant.report.recommendation.recommended_status == LifecycleRecommendation.NEEDS_REVIEW
    assert all(item.comparison == ClaimVerdict.INSUFFICIENT_EVIDENCE for item in irrelevant.comparisons)
    unknown_query = task.model_copy(update={"query_template_id": "query_template_other"})
    with pytest.raises(Exception, match="catalogue"):
        verifier.verify_with_runbook(unknown_query, lesson, references["runbook_sqlite_index"])
