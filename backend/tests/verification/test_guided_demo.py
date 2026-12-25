"""The guided UI uses real isolated services and receives resolvable bundled evidence."""

from fastapi.testclient import TestClient

from backend.app.main import create_app


def test_guided_demo_and_fixture_catalogue(monkeypatch, tmp_path):
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "disabled")
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "user.sqlite3"))
    client = TestClient(create_app(configure_logs=False))
    fixtures = client.get("/api/v1/verification/fixtures")
    assert fixtures.status_code == 200
    assert any(f["fixture_id"] == "fixture_sqlite_orders_v1" and f["checksum"] for f in fixtures.json())
    response = client.post("/api/v1/demo/run", json={})
    assert response.status_code == 200
    data = response.json()
    assert data["alpha"]["lifecycle_status"] == "VERIFIED"
    assert data["beta"]["memory_usage"]["status"] == "APPLIED"
    assert data["challenge"]["lifecycle_status"] == "QUARANTINED"
    assert data["wrong_context"]["blocked"] is True
    for name in ("alpha", "beta", "challenge"):
        ids = {e["record"]["evidence_id"] for e in data["evidence"][name]}
        assert ids
        for claim in data[name]["verification_report"]["claim_assessments"]:
            assert set(claim["evidence_ids"]) <= ids
    assert client.post("/api/v1/demo/run", json={"unexpected": True}).status_code == 422


def test_demo_requires_admin(monkeypatch, tmp_path):
    import json

    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "required")
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "user.sqlite3"))
    token = "a" * 40
    monkeypatch.setenv("MEMORY_API_KEYS", json.dumps([{"principal": "reader", "roles": ["auditor"], "token": token}]))
    client = TestClient(create_app(configure_logs=False))
    assert client.post("/api/v1/demo/run", json={}).status_code == 401
    assert client.post("/api/v1/demo/run", json={}, headers={"Authorization": f"Bearer {token}"}).status_code == 403
