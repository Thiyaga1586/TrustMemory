"""API tests for /tasks/run and /tasks/{run_id}."""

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


def make_client() -> TestClient:
    return TestClient(create_app(Settings.from_env({}), configure_logs=False))


def test_run_and_fetch_task() -> None:
    client = make_client()
    response = client.post("/api/v1/tasks/run", json=load("run_request.json"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "COMPLETED"
    assert body["verification_status"] == "VERIFIED"
    assert body["mode"] == "MODE_2_SOLVE_AND_VERIFY"
    assert body["run"]["status"] == "COMPLETED"
    assert body["run"]["agent_id"] == "agent_beta"
    assert body["run_id"] == body["run"]["run_id"]
    assert body["mode_result"]["status"] == "COMPLETED"
    assert body["mode_result"]["simulated"] is True
    assert body["run"]["model_metadata"]["provider_mode"] == "FAKE"
    assert body["correlation_id"]
    assert body["mode_result"]["correlation_id"] == body["correlation_id"]
    assert response.headers["x-correlation-id"]

    fetched = client.get(f"/api/v1/tasks/{body['run_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["run_id"] == body["run_id"]
    assert fetched.json()["mode_result"]["status"] == "COMPLETED"


def test_get_unknown_run_returns_404_envelope() -> None:
    client = make_client()
    response = client.get("/api/v1/tasks/run_missing_001")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "RUN_NOT_FOUND"
    assert response.json()["error"]["message"]


def test_run_disabled_agent_returns_403_envelope() -> None:
    client = make_client()
    assert client.post("/api/v1/agents/agent_beta/disable").status_code == 200
    response = client.post("/api/v1/tasks/run", json=load("run_request.json"))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "AGENT_DISABLED"


def test_run_gamma_returns_403_role_error() -> None:
    client = make_client()
    payload = load("run_request.json")
    payload["agent_id"] = "agent_gamma"
    response = client.post("/api/v1/tasks/run", json=payload)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ACTION_NOT_PERMITTED"
    assert response.json()["error"]["details"]["agent_id"] == "agent_gamma"


def test_run_unknown_agent_and_invalid_mode_and_payload_validation() -> None:
    client = make_client()
    unknown = load("run_request.json")
    unknown["agent_id"] = "agent_missing"
    response = client.post("/api/v1/tasks/run", json=unknown)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "AGENT_NOT_FOUND"

    wrong_mode = load("run_request.json")
    wrong_mode["mode"] = "MODE_1_VERIFY_LESSON"
    mode_response = client.post("/api/v1/tasks/run", json=wrong_mode)
    assert mode_response.status_code == 422
    assert mode_response.json()["error"]["code"] == "VALIDATION_ERROR"

    invalid = client.post("/api/v1/tasks/run", json={"agent_id": "agent_beta"})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "task" in invalid.json()["error"]["message"].lower()
    # Raw input values are never echoed in validation errors.
    assert "agent_beta" not in invalid.json()["error"]["message"]


def test_run_provider_failure_returns_200_with_failed_run_and_failed_mode_result() -> None:
    client = make_client()
    payload = load("run_request.json")
    payload["task"]["task_metadata"]["fake_scenario"] = "provider_timeout"
    response = client.post("/api/v1/tasks/run", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "TIMEOUT"
    assert body["verification_status"] is None
    assert body["mode_result"]["status"] == "FAILED"
    assert body["mode_result"]["failure"]["code"] == "PROVIDER_TIMEOUT"
    assert body["run"]["failure"]["code"] == "PROVIDER_TIMEOUT"


def test_run_abstain_and_tool_failure_are_truthful() -> None:
    client = make_client()
    abstain = load("run_request.json")
    abstain["task"]["task_metadata"]["fake_scenario"] = "abstain"
    body = client.post("/api/v1/tasks/run", json=abstain).json()
    assert body["status"] == "COMPLETED"
    assert body["agent_reported_outcome"] == "ABSTAINED"
    assert body["verification_status"] is None
    assert body["mode_result"]["candidate"] is None

    failed = load("run_request.json")
    failed["task"]["task_metadata"]["fake_scenario"] = "tool_failed"
    failed_body = client.post("/api/v1/tasks/run", json=failed).json()
    assert failed_body["mode_result"]["status"] in {"FAILED", "COMPLETED"}
    assert failed_body["run"]["tool_results"][0]["status"] == "FAILED"
    assert failed_body["verification_status"] != "VERIFIED"


def test_run_without_verification_requested_leaves_candidate_unverified() -> None:
    client = make_client()
    payload = load("run_request.json")
    payload["execution_policy"]["request_verification"] = False
    body = client.post("/api/v1/tasks/run", json=payload).json()
    assert body["status"] == "COMPLETED"
    assert body["verification_status"] == "CANDIDATE"
    assert body["mode_result"]["candidate"]["lifecycle_status"] == "CANDIDATE"
    assert body["mode_result"]["verification_applied"] is False


def test_tasks_endpoint_rejects_unknown_methods_and_run_lookup_by_get() -> None:
    client = make_client()
    # GET /tasks/run is treated as a run_id lookup and returns RUN_NOT_FOUND.
    run_lookup = client.get("/api/v1/tasks/run")
    assert run_lookup.status_code == 404
    assert run_lookup.json()["error"]["code"] == "RUN_NOT_FOUND"
    assert client.post("/health").status_code == 405
    assert client.post("/api/v1/health").json()["error"]["code"] == "INVALID_REQUEST"
    assert client.post("/api/v1/agents").status_code == 405
