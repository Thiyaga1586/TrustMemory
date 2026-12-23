"""API tests for /modes/verify-lesson, /modes/solve-and-verify and /modes/runbook-verify."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.main import create_app

FIXTURES = Path(__file__).resolve().parents[2] / "app" / "contracts" / "fixtures" / "valid"


def load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def make_client(env: dict[str, str] | None = None) -> TestClient:
    return TestClient(create_app(Settings.from_env(env or {}), configure_logs=False))


def test_mode1_endpoint_success_envelope() -> None:
    client = make_client()
    response = client.post("/api/v1/modes/verify-lesson", json=load("mode1_request.json"))
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "MODE_1_VERIFY_LESSON"
    assert body["status"] == "COMPLETED"
    assert body["lifecycle_status"] == "VERIFIED"
    assert body["verification_applied"] is True
    assert body["simulated"] is True
    assert body["simulation_notes"]
    assert body["candidate"]["authority"] == "MEMBER_2_MEMORY_SERVICE"
    assert len(body["state_history"]) >= 6
    assert body["runbook_comparisons"]


def test_mode1_endpoint_pipeline_failures_are_200_mode_results() -> None:
    client = make_client()
    payload = load("mode1_request.json")
    payload["lesson_draft"] = None
    payload["lesson_text"] = "{broken json"
    body = client.post("/api/v1/modes/verify-lesson", json=payload).json()
    assert body["status"] == "FAILED"
    assert body["failure"]["code"] == "EXTRACTION_ERROR"
    assert body["candidate"] is None

    missing = copy.deepcopy(load("mode1_request.json"))
    missing["lesson_draft"]["action"]["fixture_id"] = "fixture_wrong"
    body2 = client.post("/api/v1/modes/verify-lesson", json=missing).json()
    assert body2["status"] == "FAILED"
    assert body2["failure"]["code"] == "ACTION_REJECTED"


def test_mode1_endpoint_request_validation_errors() -> None:
    client = make_client()
    payload = load("mode1_request.json")
    both = copy.deepcopy(payload)
    both["lesson_text"] = "Another input at the same time."
    response = client.post("/api/v1/modes/verify-lesson", json=both)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"

    neither = copy.deepcopy(payload)
    neither["lesson_draft"] = None
    response2 = client.post("/api/v1/modes/verify-lesson", json=neither)
    assert response2.status_code == 422
    assert response2.json()["error"]["code"] == "VALIDATION_ERROR"


def test_mode2_endpoint_success_and_gamma_403() -> None:
    client = make_client()
    response = client.post("/api/v1/modes/solve-and-verify", json=load("mode2_request.json"))
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "MODE_2_SOLVE_AND_VERIFY"
    assert body["status"] == "COMPLETED"
    assert body["lifecycle_status"] == "VERIFIED"
    assert body["agent_run"]["status"] == "COMPLETED"
    assert body["experience"]["visibility"] == "PRIVATE"

    gamma = load("mode2_request.json")
    gamma["agent_id"] = "agent_gamma"
    gamma_response = client.post("/api/v1/modes/solve-and-verify", json=gamma)
    assert gamma_response.status_code == 403
    assert gamma_response.json()["error"]["code"] == "ACTION_NOT_PERMITTED"


def test_mode2_endpoint_provider_failure_is_200_failed_result() -> None:
    client = make_client()
    payload = load("mode2_request.json")
    payload["task"]["task_metadata"]["fake_scenario"] = "provider_timeout"
    response = client.post("/api/v1/modes/solve-and-verify", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "FAILED"
    assert body["failure"]["code"] == "PROVIDER_TIMEOUT"
    assert body["agent_run"]["status"] == "TIMEOUT"


def test_mode3_endpoint_success_and_contradiction() -> None:
    client = make_client()
    response = client.post("/api/v1/modes/runbook-verify", json=load("mode3_request.json"))
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "MODE_3_RUNBOOK_VERIFY"
    assert body["status"] == "COMPLETED"
    assert body["lifecycle_status"] == "VERIFIED"
    assert body["gamma_review"] is not None
    assert body["agent_run"]["agent_id"] == "agent_gamma"
    assert body["agent_run"]["tool_results"] == []
    assert body["runbook_comparisons"]

    contradict = load("mode3_request.json")
    contradict["task"]["task_metadata"]["fake_scenario"] = "runbook_contradiction"
    body2 = make_client().post("/api/v1/modes/runbook-verify", json=contradict).json()
    assert body2["status"] == "NEEDS_REVIEW"
    assert body2["lifecycle_status"] == "NEEDS_REVIEW"
    assert any(item["comparison"] == "CONTRADICTED" for item in body2["runbook_comparisons"])


def test_mode3_endpoint_rejects_invalid_runbook_source_at_validation() -> None:
    client = make_client()
    payload = load("mode3_request.json")
    payload["runbook"]["source"] = "USER_UPLOAD"
    response = client.post("/api/v1/modes/runbook-verify", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "source" in response.json()["error"]["message"]


def test_mode3_endpoint_in_production_fails_closed_with_200_dependency_unavailable() -> None:
    client = make_client(
        {
            "APP_ENV": "production",
            "DEPENDENCY_MODE": "fake",
            "ALLOW_SIMULATED_DEPENDENCIES": "true",
            "LLM_PROVIDER": "fake",
        }
    )
    body = client.post("/api/v1/modes/runbook-verify", json=load("mode3_request.json")).json()
    assert body["status"] == "DEPENDENCY_UNAVAILABLE"
    assert body["verification_applied"] is False
    assert body["candidate"]["lifecycle_status"] == "CANDIDATE"
    assert body["failure"]["code"] == "VERIFICATION_DEPENDENCY_UNAVAILABLE"


def test_unknown_route_and_unsupported_method_use_error_envelope() -> None:
    client = make_client()
    missing = client.get("/api/v1/modes/does-not-exist")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "INVALID_REQUEST"
    assert missing.headers["x-correlation-id"] == missing.json()["correlation_id"]
    wrong_method = client.get("/api/v1/modes/verify-lesson")
    assert wrong_method.status_code == 405
    assert wrong_method.json()["error"]["code"] == "INVALID_REQUEST"
