"""Targeted integration regressions for cross-origin auth CORS and restart persistence."""

from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.contracts.modes import Mode2Request
from backend.app.contracts.tasks import TaskContext
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
from backend.app.orchestration.dependency_container import build_container
from backend.app.verification.fixtures import get_fixture
from backend.app.verification.service import RealVerifier


def test_cors_preflight_allows_auth_headers(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "memory.sqlite3"))
    monkeypatch.setenv("VERIFICATION_EVIDENCE_PATH", str(tmp_path / "evidence.sqlite3"))
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "disabled")
    app = create_app(
        Settings.from_env({"APP_ENV": "test", "DEPENDENCY_MODE": "live", "LLM_PROVIDER": "fake"}),
        configure_logs=False,
    )
    client = TestClient(app)
    for header in ("Authorization", "X-API-Key", "X-Correlation-ID", "Content-Type"):
        resp = client.options(
            "/api/v1/memory/status",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": header,
            },
        )
        assert resp.status_code == 200
        allowed = resp.headers.get("access-control-allow-headers", "").lower()
        assert header.lower() in allowed


def test_persistent_memory_and_evidence_survive_restart(tmp_path) -> None:
    settings = Settings.from_env({"APP_ENV": "test", "DEPENDENCY_MODE": "live", "LLM_PROVIDER": "fake"})
    mem_path = tmp_path / "memory.sqlite3"
    ev_path = tmp_path / "evidence.sqlite3"

    memory1 = MemoryServices.from_database(
        MemoryDatabase(MemoryDatabaseSettings(path=mem_path)),
        policy_version=settings.verification_policy_version,
        strict_eligibility=True,
    )
    verifier1 = RealVerifier(policy_version=settings.verification_policy_version, evidence_path=ev_path)
    c1 = build_container(settings, memory=LiveMemoryAdapter(memory1), verifier=verifier1)

    fixture = get_fixture("fixture_sqlite_orders_v1")
    task = TaskContext(
        task_id="task_restart_001",
        description="Test create_index restart persistence on SQLite orders fixture.",
        fault_type=fixture.fault,
        database_engine="SQLITE",
        database_version=sqlite3.sqlite_version,
        workload_profile=fixture.workload,
        fixture_id=fixture.fixture_id,
        query_template_id=fixture.metadata["query_template_id"],
        table_ids=["orders"],
        row_count_band=fixture.row_count_band,
        task_metadata={"fake_scenario": "good_slow_query_diagnosis"},
    )
    result = c1.mode_service.solve_and_verify(
        Mode2Request(task=task, agent_id="agent_alpha", idempotency_key="restart_persist_001")
    )
    assert result.candidate is not None
    assert result.verification_report is not None
    assert result.experience is not None
    lesson_id = result.candidate.lesson_id
    verification_id = result.verification_report.verification_id
    experience_id = result.experience.experience_id

    # Re-open brand new service instances against the same SQLite files.
    memory2 = MemoryServices.from_database(
        MemoryDatabase(MemoryDatabaseSettings(path=mem_path)),
        policy_version=settings.verification_policy_version,
        strict_eligibility=True,
    )
    verifier2 = RealVerifier(policy_version=settings.verification_policy_version, evidence_path=ev_path)

    reloaded_lesson = memory2.lessons.get_lesson(lesson_id)
    assert reloaded_lesson.lesson_id == lesson_id
    assert reloaded_lesson.lifecycle_status == result.lifecycle_status
    # Owner-scoped private episode survives restart and is invisible to Beta.
    alpha_ep = memory2.episodes.get_episode(experience_id, agent_id="agent_alpha")
    assert alpha_ep.experience_id == experience_id
    beta_eps = memory2.episodes.list_episodes(agent_id="agent_beta", limit=20)
    assert all(ep.experience_id != experience_id for ep in beta_eps)
    # Report and evidence resolve after restart.
    reloaded_report = verifier2.store.get_report(verification_id)
    assert reloaded_report is not None
    assert reloaded_report.verification_id == verification_id
    assert verifier2.store.list_evidence(verification_id)


def test_negative_feedback_demotes_verified_lesson_to_needs_review(tmp_path) -> None:
    from backend.app.contracts.enums import LessonLifecycleStatus, OutcomeType
    from backend.app.contracts.retrieval import OutcomeFeedback, RetrievalQuery

    settings = Settings.from_env({"APP_ENV": "test", "DEPENDENCY_MODE": "live", "LLM_PROVIDER": "fake"})
    memory = MemoryServices.from_database(
        MemoryDatabase(MemoryDatabaseSettings(path=tmp_path / "memory.sqlite3")),
        policy_version=settings.verification_policy_version,
        strict_eligibility=True,
    )
    verifier = RealVerifier(
        policy_version=settings.verification_policy_version, evidence_path=tmp_path / "evidence.sqlite3"
    )
    c = build_container(settings, memory=LiveMemoryAdapter(memory), verifier=verifier)
    fixture = get_fixture("fixture_sqlite_orders_v1")
    task = TaskContext(
        task_id="task_neg_fb_001",
        description="Verify negative feedback triggers NEEDS_REVIEW demotion.",
        fault_type=fixture.fault,
        database_engine="SQLITE",
        database_version=sqlite3.sqlite_version,
        workload_profile=fixture.workload,
        fixture_id=fixture.fixture_id,
        query_template_id=fixture.metadata["query_template_id"],
        table_ids=["orders"],
        row_count_band=fixture.row_count_band,
        task_metadata={"fake_scenario": "good_slow_query_diagnosis"},
    )
    result = c.mode_service.solve_and_verify(
        Mode2Request(task=task, agent_id="agent_alpha", idempotency_key="neg_fb_001")
    )
    assert result.candidate is not None
    assert result.lifecycle_status is LessonLifecycleStatus.VERIFIED
    lesson = memory.lessons.get_lesson(result.candidate.lesson_id)

    # Record a measured FAILURE feedback matching the exact lesson scope/version (as in seed 7103 step 12).
    c.memory.record_outcome(
        OutcomeFeedback(
            feedback_id="fb_neg_demote_001",
            agent_id="agent_beta",
            run_id="run_neg_fb_001",
            lesson_id=lesson.lesson_id,
            lesson_version=lesson.version,
            scope=lesson.draft.scope,
            outcome=OutcomeType.FAILURE,
            metrics={"improved": 0.0, "performance_conclusive": 0.0},
            reason="Measured downstream application failed to establish expected benefit.",
        )
    )
    demoted = memory.lessons.get_lesson(lesson.lesson_id)
    assert demoted.lifecycle_status is LessonLifecycleStatus.NEEDS_REVIEW
    # Demoted lesson must immediately disappear from trusted retrieval.
    ret = c.memory.retrieve_lessons(
        RetrievalQuery(
            request_id="req_after_demote",
            agent_id="agent_beta",
            task_context=task,
            query_text=task.description,
            top_k=3,
            include_conditional=True,
        )
    )
    assert all(hit.lesson.lesson_id != lesson.lesson_id for hit in ret.results)
