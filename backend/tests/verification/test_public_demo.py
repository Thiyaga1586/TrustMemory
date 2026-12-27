"""Security, isolation, rate-limit, and Alpha->Beta transfer tests for the public demo API."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.main import create_app


def _make_app(tmp_path, monkeypatch, *, demo_mode: str = "true", auth_mode: str = "required"):
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "prod_memory.sqlite3"))
    monkeypatch.setenv("VERIFICATION_EVIDENCE_PATH", str(tmp_path / "prod_evidence.sqlite3"))
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", auth_mode)
    monkeypatch.setenv("DEMO_MODE", demo_mode)
    token = "curator-public-demo-test-token-1234567890"
    monkeypatch.setenv(
        "MEMORY_API_KEYS",
        json.dumps([{"principal": "curator_ops", "roles": ["curator", "verifier", "auditor"], "token": token}]),
    )
    settings = Settings.from_env(
        {
            "APP_ENV": "test",
            "DEPENDENCY_MODE": "live",
            "LLM_PROVIDER": "fake",
            "DEMO_MODE": demo_mode,
        }
    )
    return create_app(settings, configure_logs=False), token


def test_public_demo_catalog_and_alpha_beta_transfer_isolation(tmp_path, monkeypatch):
    app, token = _make_app(tmp_path, monkeypatch)
    client = TestClient(app)

    cat = client.get("/api/v1/demo/catalog")
    assert cat.status_code == 200, cat.text
    cat_data = cat.json()
    assert len(cat_data["fixtures"]) == 4
    assert len(cat_data["runbooks"]) >= 4
    assert cat_data["provider_mode"] == "FAKE"
    assert cat_data["limits"]["remaining_today"] == 60

    # Protected production endpoints remain 401 without auth.
    sample_task = {
        "task_id": "t_auth_check",
        "description": "Auth boundary verification task.",
        "fault_type": "SLOW_QUERY",
        "database_engine": "SQLITE",
        "database_version": "3.46.1",
        "workload_profile": "READ_HEAVY",
        "fixture_id": "fixture_sqlite_orders_v1",
        "query_template_id": "query_template_orders_lookup",
        "table_ids": ["orders"],
        "row_count_band": "MEDIUM",
    }
    assert (
        client.post(
            "/api/v1/modes/solve-and-verify",
            json={"task": sample_task, "agent_id": "agent_alpha"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/modes/verify-lesson",
            json={
                "task_context": sample_task,
                "lesson_text": "Index orders(customer_id) improved latency.",
                "source_agent_id": "agent_alpha",
            },
        ).status_code
        == 401
    )
    assert client.post("/api/v1/demo/run", json={}).status_code == 401
    assert client.get("/api/v1/memory/status").status_code == 401
    assert client.get("/api/v1/transfer/decisions").status_code == 401

    # Run public Mode 2 Alpha -> verification -> Beta transfer without credentials.
    res = client.post(
        "/api/v1/demo/experiment",
        json={
            "fixture_id": "fixture_sqlite_orders_v1",
            "mode": "mode2",
            "description": "Speed up customer lookup on orders without changing rows.",
            "include_beta_transfer": True,
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["isolated_workspace"] is True
    assert data["primary"]["lifecycle_status"] == "VERIFIED"
    assert data["primary"]["verification_report"]["is_simulated"] is False
    assert data["evidence"]
    assert data["beta"] is not None
    assert data["beta"]["memory_usage"]["status"] == "APPLIED"
    assert data["beta"]["applied_lesson"]["lesson_id"] == data["primary"]["candidate"]["lesson_id"]
    assert data["transfer_decisions"]
    assert data["contract"] is not None
    assert data["budget"]["remaining_today"] == 59

    # Production memory must remain completely untouched (0 lessons).
    mem_lessons = client.get(
        "/api/v1/memory/lessons",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert mem_lessons.status_code == 200
    assert mem_lessons.json()["lessons"] == []


def test_public_demo_mode1_mode3_and_input_validation(tmp_path, monkeypatch):
    app, _ = _make_app(tmp_path, monkeypatch)
    client = TestClient(app)

    m1 = client.post(
        "/api/v1/demo/experiment",
        json={
            "fixture_id": "fixture_sqlite_cache_v1",
            "mode": "mode1",
            "description": "Cache repeated safe reads on orders lookup.",
            "lesson_kind": "draft",
        },
    )
    assert m1.status_code == 200, m1.text
    assert m1.json()["primary"]["lifecycle_status"] == "VERIFIED"
    assert m1.json()["beta"] is None

    m3 = client.post(
        "/api/v1/demo/experiment",
        json={
            "fixture_id": "fixture_sqlite_lock_v1",
            "mode": "mode3",
            "description": "Retry bounded locking contention safely.",
        },
    )
    assert m3.status_code == 200, m3.text
    assert m3.json()["primary"]["lifecycle_status"] == "VERIFIED"

    # Reject non-predefined fixtures or unexpected fields.
    bad_fix = client.post(
        "/api/v1/demo/experiment",
        json={"fixture_id": "fixture_sqlite_write_v1", "mode": "mode2", "description": "Valid length description."},
    )
    assert bad_fix.status_code == 422
    bad_extra = client.post(
        "/api/v1/demo/experiment",
        json={"fixture_id": "fixture_sqlite_orders_v1", "provider_route": "local"},
    )
    assert bad_extra.status_code == 422


def test_public_demo_disabled_and_rate_limits_fail_closed(tmp_path, monkeypatch):
    app_off, _ = _make_app(tmp_path, monkeypatch, demo_mode="false")
    client_off = TestClient(app_off)
    assert client_off.get("/api/v1/demo/catalog").status_code == 403
    assert client_off.post("/api/v1/demo/experiment", json={}).status_code == 403

    monkeypatch.setenv("PUBLIC_DEMO_IP_PER_MINUTE", "1")
    monkeypatch.setenv("PUBLIC_DEMO_GLOBAL_PER_DAY", "2")
    app_lim, token = _make_app(tmp_path, monkeypatch, demo_mode="true")
    client_lim = TestClient(app_lim)
    ok = client_lim.post(
        "/api/v1/demo/experiment",
        json={"fixture_id": "fixture_sqlite_orders_v1", "mode": "mode1"},
        headers={"X-Real-IP": "203.0.113.10"},
    )
    assert ok.status_code == 200
    limited_ip = client_lim.post(
        "/api/v1/demo/experiment",
        json={"fixture_id": "fixture_sqlite_orders_v1", "mode": "mode1"},
        headers={"X-Real-IP": "203.0.113.10"},
    )
    assert limited_ip.status_code == 429

    # Different IP hits global daily cap on 3rd call (2nd allowed, 3rd blocked).
    ok2 = client_lim.post(
        "/api/v1/demo/experiment",
        json={"fixture_id": "fixture_sqlite_orders_v1", "mode": "mode1"},
        headers={"X-Real-IP": "203.0.113.11"},
    )
    assert ok2.status_code == 200
    limited_global = client_lim.post(
        "/api/v1/demo/experiment",
        json={"fixture_id": "fixture_sqlite_orders_v1", "mode": "mode1"},
        headers={"X-Real-IP": "203.0.113.12"},
    )
    assert limited_global.status_code == 429

    # Authenticated live mode limiter works independently.
    monkeypatch.setenv("LIVE_MODE_RATE_LIMIT_PER_MINUTE", "1")
    app_auth, token = _make_app(tmp_path, monkeypatch, demo_mode="true")
    client_auth = TestClient(app_auth)
    cat = client_auth.get("/api/v1/verification/fixtures", headers={"Authorization": f"Bearer {token}"}).json()
    assert cat
    payload = {
        "task_context": {
            "task_id": "t1",
            "description": "Test authenticated rate limit.",
            "fault_type": "SLOW_QUERY",
            "database_engine": "SQLITE",
            "database_version": "3.46.1",
            "workload_profile": "READ_HEAVY",
            "fixture_id": "fixture_sqlite_orders_v1",
            "query_template_id": "query_template_orders_lookup",
            "table_ids": ["orders"],
            "row_count_band": "MEDIUM",
        },
        "lesson_text": "We created an index on orders(customer_id) and improved query latency.",
        "source_agent_id": "agent_alpha",
    }
    first_auth = client_auth.post(
        "/api/v1/modes/verify-lesson",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
    )
    assert first_auth.status_code == 200
    second_auth = client_auth.post(
        "/api/v1/modes/verify-lesson",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
    )
    assert second_auth.status_code == 429
