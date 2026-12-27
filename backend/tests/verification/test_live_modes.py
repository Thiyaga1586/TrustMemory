"""Real HTTP mode integration across orchestration, persistent memory and verification."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from test_real_verifier import candidate

from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.verification.fixtures import get_fixture
from backend.app.verification.service import _canonical_task


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "memory.db"))
    monkeypatch.setenv("VERIFICATION_EVIDENCE_PATH", str(tmp_path / "evidence.db"))
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "disabled")
    return create_app(
        Settings.from_env({"APP_ENV": "test", "DEPENDENCY_MODE": "live", "LLM_PROVIDER": "fake"})
    )


def test_all_three_live_modes_and_cold_transfer(app):
    lesson = candidate()
    task = _canonical_task(lesson.draft, lesson.draft.action.fixture_id)
    client = TestClient(app)
    response = client.post(
        "/api/v1/modes/verify-lesson",
        json={
            "task_context": task.model_dump(mode="json"),
            "lesson_draft": lesson.draft.model_dump(mode="json"),
            "idempotency_key": "mode1_live_test",
        },
    )
    assert response.status_code == 200, response.text
    mode1 = response.json()
    assert mode1["status"] == "COMPLETED", mode1
    assert mode1["candidate"]["lifecycle_status"] == "VERIFIED"
    report = mode1["verification_report"]
    assert report["is_simulated"] is False
    evidence = client.get(f"/api/v1/verification/{report['verification_id']}/evidence")
    assert evidence.status_code == 200 and evidence.json()
    beta = task.model_copy(
        update={"task_id": "task_cold_beta", "task_metadata": {"fake_scenario": "use_retrieved_lesson"}}
    )
    response = client.post(
        "/api/v1/modes/solve-and-verify",
        json={
            "task": beta.model_dump(mode="json"),
            "agent_id": "agent_beta",
            "idempotency_key": "mode2_live_test",
        },
    )
    assert response.status_code == 200, response.text
    mode2 = response.json()
    assert mode2["status"] == "COMPLETED", mode2
    assert mode2["verification_report"]["is_simulated"] is False
    assert mode2["memory_usage"]["status"] == "APPLIED", mode2["memory_usage"]
    assert mode2["applied_lesson"]["lesson_id"] == mode1["candidate"]["lesson_id"]
    assert mode2["outcome_feedback"] is not None
    assert app.state.container.memory.build_starter_pack("agent_beta", beta).lessons
    books = client.get("/api/v1/verification/runbooks").json()
    book = next(book for book in books if book["runbook_id"].endswith("index"))
    response = client.post(
        "/api/v1/modes/runbook-verify",
        json={
            "task": task.model_dump(mode="json"),
            "lesson_draft": lesson.draft.model_dump(mode="json"),
            "runbook": book,
            "idempotency_key": "mode3_live_test",
        },
    )
    assert response.status_code == 200, response.text
    mode3 = response.json()
    assert mode3["status"] in ("COMPLETED", "NEEDS_REVIEW"), mode3
    assert mode3["verification_report"]["is_simulated"] is False
    wrong = beta.model_copy(update={"workload_profile": get_fixture("fixture_sqlite_write_v1").workload})
    assert not app.state.container.memory.build_starter_pack("agent_beta", wrong).lessons


def test_parallel_real_verifier_requests(app):
    verifier = app.state.container.verifier
    with ThreadPoolExecutor(max_workers=4) as pool:
        reports = list(
            pool.map(
                lambda index: verifier.verify_lesson(
                    candidate().model_copy(update={"lesson_id": f"parallel_{index}"}),
                    "verification-policy-2026.1",
                ),
                range(8),
            )
        )
    assert len({report.verification_id for report in reports}) == 8
    for report in reports:
        assert verifier.store.get_report(report.verification_id) == report
        assert all(
            verifier.store.get_evidence(evidence_id)
            for claim in report.claim_assessments
            for evidence_id in claim.evidence_ids
        )


@pytest.mark.parametrize(
    ("fixture_id", "runbook_suffix", "action"),
    [
        (
            "fixture_sqlite_orders_v1",
            "index",
            {
                "action_id": "create_index",
                "table_id": "orders",
                "column_ids": ["customer_id"],
                "expected_effects": ["Improve lookup latency"],
            },
        ),
        ("fixture_sqlite_analyze_v1", "statistics", {"action_id": "analyze_table", "table_id": "orders"}),
        (
            "fixture_sqlite_lock_v1",
            "locking",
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
            "cache",
            {
                "action_id": "cache_read_query",
                "query_template_id": "query_template_orders_lookup",
                "ttl_seconds": 30,
            },
        ),
    ],
)
def test_each_action_through_each_mode(app, fixture_id, runbook_suffix, action):
    from backend.app.contracts.lessons import LessonDraft

    lesson = candidate(fixture_id)
    draft = lesson.draft.model_dump(mode="json")
    draft["action"] = {"fixture_id": fixture_id, "database_engine": "SQLITE", **action}
    draft = LessonDraft.model_validate(draft)
    task = _canonical_task(draft, fixture_id).model_dump(mode="json")
    client = TestClient(app)
    book = next(
        book
        for book in client.get("/api/v1/verification/runbooks").json()
        if book["runbook_id"].endswith(runbook_suffix)
    )
    for route, payload in [
        ("verify-lesson", {"task_context": task, "lesson_draft": draft.model_dump(mode="json")}),
        ("solve-and-verify", {"task": task, "agent_id": "agent_alpha"}),
        ("runbook-verify", {"task": task, "lesson_draft": draft.model_dump(mode="json"), "runbook": book}),
    ]:
        response = client.post(f"/api/v1/modes/{route}", json=payload)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["verification_report"] is not None, (route, result.get("failure"))
        assert result["verification_report"]["is_simulated"] is False
        assert result["verification_report"]["fixture_runs"], (route, result.get("failure"))
        assert result["verification_applied"] is True, (route, result.get("failure"))
        if action["action_id"] in ("analyze_table", "create_index"):
            # Evidence-bound lifecycle assertion: neither ANALYZE (planner may keep existing index
            # on SQLite 3.49.1) nor timing-sensitive create_index (strict IQR gate can return
            # performance_conclusive=0 on host jitter) may be VERIFIED without improved=1 on
            # both target and holdout fixtures.
            evidence = client.get(
                f"/api/v1/verification/{result['verification_report']['verification_id']}/evidence"
            ).json()
            sandbox_rows = [e["payload"] for e in evidence if e["record"]["evidence_type"] == "SANDBOX_RUN"]
            assert sandbox_rows
            assert all(row.get("metrics", {}).get("correct") == 1 for row in sandbox_rows)
            if action["action_id"] == "create_index":
                assert all(row.get("metrics", {}).get("plan_changed") == 1 for row in sandbox_rows)
            all_improved = all(row.get("metrics", {}).get("improved") == 1 for row in sandbox_rows)
            if all_improved:
                assert result["lifecycle_status"] == "VERIFIED", (route, result["claims"])
            else:
                assert result["lifecycle_status"] in ("NEEDS_REVIEW", "QUARANTINED"), (
                    route,
                    result["lifecycle_status"],
                    result["claims"],
                )
        else:
            assert result["lifecycle_status"] == "VERIFIED", (route, result["claims"])


def test_live_modes_require_credentials(tmp_path, monkeypatch):
    import json

    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "memory.db"))
    monkeypatch.setenv("VERIFICATION_EVIDENCE_PATH", str(tmp_path / "evidence.db"))
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "required")
    token = "agent-alpha-token-for-integration-test-1234"
    monkeypatch.setenv(
        "MEMORY_API_KEYS",
        json.dumps(
            [{"principal": "agent_alpha", "roles": ["agent"], "agent_id": "agent_alpha", "token": token}]
        ),
    )
    app = create_app(
        Settings.from_env({"APP_ENV": "test", "DEPENDENCY_MODE": "live", "LLM_PROVIDER": "fake"})
    )
    client = TestClient(app)
    lesson = candidate()
    task = _canonical_task(lesson.draft, lesson.draft.action.fixture_id).model_dump(mode="json")
    payload = {"task": task, "agent_id": "agent_beta"}
    route = "/api/v1/modes/solve-and-verify"
    assert client.post(route, json=payload).status_code == 401
    headers = {"X-API-Key": token}
    assert client.post(route, json=payload, headers=headers).status_code == 403
    assert (
        client.post(
            "/api/v1/modes/verify-lesson",
            json={"task_context": task, "lesson_draft": lesson.draft.model_dump(mode="json")},
            headers=headers,
        ).status_code
        == 403
    )
    assert client.post(route, json={**payload, "agent_id": "agent_alpha"}, headers=headers).status_code == 200


def test_reverification_idempotency_and_conflict(app):
    lesson = candidate()
    task = _canonical_task(lesson.draft, lesson.draft.action.fixture_id)
    client = TestClient(app)
    response = client.post(
        "/api/v1/modes/verify-lesson",
        json={
            "task_context": task.model_dump(mode="json"),
            "lesson_draft": lesson.draft.model_dump(mode="json"),
            "idempotency_key": "recheck_publish",
        },
    )
    assert response.status_code == 200
    record = response.json()["candidate"]
    assert record["lifecycle_status"] == "VERIFIED"
    body = {
        "lesson_id": record["lesson_id"],
        "version": record["version"],
        "idempotency_key": "repeat_recheck",
    }

    def call():
        with TestClient(app) as c:
            return c.post("/api/v1/verification/reverify", json=body)

    with ThreadPoolExecutor(max_workers=3) as pool:
        responses = list(pool.map(lambda _: call(), range(3)))
    assert all(result.status_code == 200 for result in responses), [r.text for r in responses]
    values = [r.json() for r in responses]
    assert len({r["verification_id"] for r in values}) == 1
    assert values[0]["verification_id"] != record["verification_id"]
    conflict = client.post("/api/v1/verification/reverify", json={**body, "version": record["version"] + 1})
    assert conflict.status_code == 409
