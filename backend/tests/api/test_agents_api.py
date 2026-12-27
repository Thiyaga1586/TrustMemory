"""API tests for agent registry endpoints and diagnostics."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.contracts.base import utc_now
from backend.app.core.config import Settings
from backend.app.main import create_app


def make_client(env: dict[str, str] | None = None) -> TestClient:
    return TestClient(create_app(Settings.from_env(env or {}), configure_logs=False))


def test_list_and_get_agents() -> None:
    client = make_client()
    response = client.get("/api/v1/agents")
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 3
    assert [agent["agent_id"] for agent in body["agents"]] == ["agent_alpha", "agent_beta", "agent_gamma"]

    one = client.get("/api/v1/agents/agent_gamma")
    assert one.status_code == 200
    gamma = one.json()
    assert gamma["role"] == "RUNBOOK_ADVERSARIAL_REVIEW"
    assert gamma["permitted_action_ids"] == []
    assert gamma["maximum_tool_steps"] == 0


def test_get_unknown_agent_returns_standard_error_envelope_with_correlation_id() -> None:
    client = make_client()
    response = client.get("/api/v1/agents/agent_missing", headers={"X-Correlation-ID": "corr_client_001"})
    assert response.status_code == 404
    assert response.headers["x-correlation-id"] == "corr_client_001"
    body = response.json()
    assert body["error"]["code"] == "AGENT_NOT_FOUND"
    assert body["error"]["correlation_id"] == "corr_client_001"
    assert body["correlation_id"] == "corr_client_001"
    assert "traceback" not in response.text.lower()


def test_enable_disable_round_trip_and_duplicate_toggle() -> None:
    client = make_client()
    disabled = client.post("/api/v1/agents/agent_beta/disable")
    assert disabled.status_code == 200
    assert disabled.json()["enabled"] is False
    assert disabled.json()["agent"]["enabled"] is False

    disabled_again = client.post("/api/v1/agents/agent_beta/disable")
    assert disabled_again.status_code == 200
    assert disabled_again.json()["enabled"] is False

    enabled = client.post("/api/v1/agents/agent_beta/enable")
    assert enabled.status_code == 200
    assert enabled.json()["enabled"] is True

    missing = client.post("/api/v1/agents/agent_missing/disable")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "AGENT_NOT_FOUND"


def test_health_and_dependencies_labels_are_honest() -> None:
    client = make_client()
    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["service"] == "trustmemory-member1"
    assert body["provider_mode"] == "FAKE"
    assert body["simulated_dependencies"] is True

    deps = client.get("/api/v1/dependencies")
    assert deps.status_code == 200
    data = deps.json()
    assert data["simulated"] is True
    by_name = {item["dependency"]: item for item in data["dependencies"]}
    assert set(by_name) == {"provider", "memory", "verification", "action_executor"}
    assert all(item["mode"] == "FAKE" and item["is_simulated"] is True for item in by_name.values())
    assert by_name["provider"]["implementation"] == "FakeProvider"
    assert by_name["memory"]["implementation"] == "FakeMemoryAdapter"
    assert by_name["verification"]["implementation"] == "FakeVerifierClient"
    assert data["settings"]["llm_provider"] == "fake"
    assert "sk-" not in deps.text


def test_diagnostics_never_leak_configured_secrets_or_urls() -> None:
    client = make_client(
        {
            "LLM_PROVIDER": "openai_compatible",
            "LLM_BASE_URL": "https://llm.example.invalid/v1",
            "LLM_API_KEY": "sk-super-secret-value-1234567890",
            "LLM_MODEL": "demo-model",
            "APP_ENV": "development",
            "DEPENDENCY_MODE": "fake",
        }
    )
    for path in ("/health", "/api/v1/health", "/api/v1/dependencies", "/api/v1/agents"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "sk-super-secret-value-1234567890" not in response.text
        assert "llm.example.invalid" not in response.text
    deps = client.get("/api/v1/dependencies").json()
    assert deps["settings"]["llm_api_key_configured"] is True
    assert deps["settings"]["llm_base_url_configured"] is True
    assert deps["settings"]["llm_provider"] == "openai_compatible"


def test_cors_headers_for_configured_frontend_origin() -> None:
    client = make_client()
    response = client.options(
        "/api/v1/agents",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "X-Correlation-ID",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "x-correlation-id" in response.headers.get("access-control-allow-headers", "").lower()
    actual = client.get("/api/v1/agents", headers={"Origin": "http://localhost:5173"})
    assert actual.status_code == 200
    assert actual.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "x-correlation-id" in actual.headers.get("access-control-expose-headers", "").lower()


def test_root_and_openapi_available() -> None:
    client = make_client()
    assert client.get("/").status_code == 200
    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    paths = schema.json()["paths"]
    for expected in (
        "/api/v1/agents",
        "/api/v1/agents/{agent_id}",
        "/api/v1/tasks/run",
        "/api/v1/tasks/{run_id}",
        "/api/v1/modes/verify-lesson",
        "/api/v1/modes/solve-and-verify",
        "/api/v1/modes/runbook-verify",
    ):
        assert expected in paths, expected


def test_malformed_correlation_id_is_replaced() -> None:
    client = make_client()
    response = client.get("/health", headers={"X-Correlation-ID": "bad id with spaces!!"})
    assert response.status_code == 200
    header = response.headers["x-correlation-id"]
    assert header.startswith("corr_")
    assert header != "bad id with spaces!!"


def test_enable_disable_requires_curator_or_admin_in_live_mode(tmp_path) -> None:
    from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
    from backend.app.memory.api.security import MemoryApiSecurity, hash_token
    from backend.app.memory.api.services import MemoryServices
    from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
    from backend.app.orchestration.dependency_container import build_container
    from backend.app.verification.service import RealVerifier

    agent_key = "a" * 36
    curator_key = "c" * 36
    settings = Settings.from_env({"APP_ENV": "test", "DEPENDENCY_MODE": "live", "LLM_PROVIDER": "fake"})
    services = MemoryServices.from_database(
        MemoryDatabase(MemoryDatabaseSettings(path=tmp_path / "memory.sqlite3")),
        policy_version=settings.verification_policy_version,
    )
    verifier = RealVerifier(
        policy_version=settings.verification_policy_version,
        evidence_path=tmp_path / "evidence.sqlite3",
    )
    container = build_container(settings, memory=LiveMemoryAdapter(services), verifier=verifier)
    app = create_app(settings, container=container, configure_logs=False)
    app.state.memory_security = MemoryApiSecurity.build(
        mode="required",
        keys=[
            {"principal": "agent_beta", "roles": ["agent"], "agent_id": "agent_beta", "token_sha256": hash_token(agent_key)},
            {"principal": "curator_ops", "roles": ["curator"], "token_sha256": hash_token(curator_key)},
        ],
    )
    client = TestClient(app)

    assert client.post("/api/v1/agents/agent_beta/disable").status_code == 401
    assert client.post(
        "/api/v1/agents/agent_beta/disable",
        headers={"Authorization": f"Bearer {agent_key}"},
    ).status_code == 403
    ok = client.post(
        "/api/v1/agents/agent_beta/disable",
        headers={"Authorization": f"Bearer {curator_key}"},
    )
    assert ok.status_code == 200
    assert ok.json()["enabled"] is False
    ok_enable = client.post(
        "/api/v1/agents/agent_beta/enable",
        headers={"Authorization": f"Bearer {curator_key}"},
    )
    assert ok_enable.status_code == 200
    assert ok_enable.json()["enabled"] is True
