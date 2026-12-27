"""HTTP tests for the Member 2 memory API (/api/v1/memory)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.contracts.lessons import LessonRecord
from backend.app.contracts.retrieval import task_context_hash
from backend.app.contracts.tasks import TaskContext
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.memory.api import MemoryApiSecurity, MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseBusyError
from backend.tests.memory.memory_seed import load_fixture, make_report

API = "/api/v1/memory"

# Test credentials (>= 32 chars). The default client acts as an operator; agents use their own keys.
OPERATOR_TOKEN = "test-operator-token-0123456789abcdef"
AGENT_ALPHA_TOKEN = "test-agent-alpha-token-0123456789abc"
AGENT_BETA_TOKEN = "test-agent-beta-token-0123456789abcd"
AS_ALPHA = {"Authorization": f"Bearer {AGENT_ALPHA_TOKEN}"}
AS_BETA = {"Authorization": f"Bearer {AGENT_BETA_TOKEN}"}


def test_security(*, accept_simulated_reports: bool = True) -> MemoryApiSecurity:
    return MemoryApiSecurity.build(
        accept_simulated_reports=accept_simulated_reports,
        keys=[
            {"principal": "reviewer_1", "roles": ["curator", "verifier", "conflict_reviewer", "auditor"],
             "token": OPERATOR_TOKEN},
            {"principal": "agent_alpha", "roles": ["agent"], "agent_id": "agent_alpha", "token": AGENT_ALPHA_TOKEN},
            {"principal": "agent_beta", "roles": ["agent"], "agent_id": "agent_beta", "token": AGENT_BETA_TOKEN},
        ],
    )


test_security.__test__ = False  # helper, not a test


@pytest.fixture
def services(memory_db: MemoryDatabase) -> MemoryServices:
    return MemoryServices.from_database(memory_db)


@pytest.fixture
def client(services: MemoryServices) -> TestClient:
    app = create_app(Settings.from_env({}), configure_logs=False)
    app.state.memory_services = services
    app.state.memory_security = test_security()
    return TestClient(app, headers={"Authorization": f"Bearer {OPERATOR_TOKEN}"})


def draft(**changes: Any) -> dict[str, Any]:
    data = copy.deepcopy(load_fixture("lesson_draft"))
    data.update(changes)
    return data


def publish(client: TestClient, key: str = "idem_1", **changes: Any) -> dict[str, Any]:
    response = client.post(f"{API}/lessons/candidates", json={"draft": draft(**changes), "idempotency_key": key})
    assert response.status_code in (200, 201), response.text
    return response.json()["record"]


def verify(client: TestClient, record: dict[str, Any], *, vid: str = "ver_api_001", **kwargs: Any) -> dict[str, Any]:
    report = make_report(LessonRecord.model_validate(record), verification_id=vid, **kwargs)
    response = client.post(f"{API}/verification-reports", json=report.model_dump(mode="json"))
    assert response.status_code == 200, response.text
    return response.json()


def error(response) -> dict[str, Any]:
    body = response.json()
    assert set(body) == {"error", "correlation_id"}
    assert body["correlation_id"] == response.headers["x-correlation-id"]
    return body["error"]


# ------------------------------------------------------------- wiring
def test_status_reports_live_sqlite_memory(client: TestClient) -> None:
    body = client.get(f"{API}/status").json()
    assert body["memory_mode"] == "LIVE"
    assert body["schema_up_to_date"] and body["fts5_available"] and body["foreign_keys"]
    assert body["journal_mode"] == "wal"
    assert body["search_index"]["in_sync"]
    assert body["verification_policy_version"] == "verification-policy-2026.1"
    assert body["trust_policy_version"] == "trust-policy-2026.1"


def test_services_are_created_lazily_from_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "lazy" / "memory.sqlite3"
    monkeypatch.setenv("MEMORY_DB_PATH", str(db_file))
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "disabled")
    monkeypatch.setenv("APP_ENV", "test")
    app = create_app(Settings.from_env({}), configure_logs=False)
    assert getattr(app.state, "memory_services", None) is None
    assert not db_file.exists()  # creating the app never touches the database
    with TestClient(app) as lazy:
        assert lazy.get(f"{API}/status").status_code == 200
        assert lazy.get("/health").status_code == 200  # Member 1 routes unaffected
    assert db_file.exists()
    assert isinstance(app.state.memory_services, MemoryServices)


def test_memory_routes_are_in_openapi(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    for path in ("/api/v1/memory/retrieve", "/api/v1/memory/starter-packs", "/api/v1/memory/conflicts/detect"):
        assert path in paths
    assert "/api/v1/tasks/run" in paths  # existing routes still present


# ------------------------------------------------------------- episodes
def test_episode_record_read_and_privacy(client: TestClient) -> None:
    experience = load_fixture("experience_record")
    first = client.post(f"{API}/episodes", json=experience, headers=AS_ALPHA)
    assert first.status_code == 201
    receipt = first.json()
    assert receipt["recorded"] and receipt["visibility"] == "PRIVATE" and receipt["memory_mode"] == "LIVE"
    assert receipt["is_simulated"] is False
    assert client.post(f"{API}/episodes", json=experience, headers=AS_ALPHA).status_code == 200  # replay

    changed = {**experience, "summary": "A different summary for the same experience id."}
    conflict = client.post(f"{API}/episodes", json=changed, headers=AS_ALPHA)
    assert conflict.status_code == 409  # same experience_id, different content

    owner = experience["agent_id"]
    got = client.get(f"{API}/episodes/{experience['experience_id']}", params={"agent_id": owner}, headers=AS_ALPHA)
    assert got.status_code == 200 and got.json()["experience_id"] == experience["experience_id"]
    other = client.get(f"{API}/episodes/{experience['experience_id']}", params={"agent_id": "agent_beta"},
                       headers=AS_BETA)
    assert other.status_code == 404 and error(other)["code"] == "INVALID_REQUEST"  # not beta's episode

    listing = client.get(f"{API}/episodes", params={"agent_id": owner}, headers=AS_ALPHA).json()
    assert listing["count"] == 1
    assert client.get(f"{API}/episodes", params={"agent_id": "agent_beta"}, headers=AS_BETA).json()["count"] == 0
    assert client.get(f"{API}/episodes", headers=AS_ALPHA).status_code == 422  # agent_id is required
    assert client.get(f"{API}/episodes", params={"agent_id": "bad id"}, headers=AS_ALPHA).status_code == 422


def test_invalid_episode_body_uses_error_envelope(client: TestClient) -> None:
    response = client.post(f"{API}/episodes", json={"experience_id": "x"}, headers=AS_ALPHA)
    assert response.status_code == 422
    err = error(response)
    assert err["code"] == "VALIDATION_ERROR" and err["stage"] == "REQUEST_VALIDATION"


# ------------------------------------------------------------- lessons
def test_publish_candidate_is_idempotent_and_conflicts_are_409(client: TestClient) -> None:
    body = {"draft": draft(), "idempotency_key": "idem_1"}
    created = client.post(f"{API}/lessons/candidates", json=body)
    assert created.status_code == 201
    out = created.json()
    assert out["created"] is True and out["memory_tier"] == "SHARED"
    assert out["record"]["lifecycle_status"] == "CANDIDATE" and out["record"]["version"] == 1
    replay = client.post(f"{API}/lessons/candidates", json=body)
    assert replay.status_code == 200 and replay.json()["record"]["lesson_id"] == out["record"]["lesson_id"]

    clash = client.post(
        f"{API}/lessons/candidates", json={"draft": draft(title="Another title entirely"), "idempotency_key": "idem_1"}
    )
    assert clash.status_code == 409
    assert error(clash)["code"] == "CANDIDATE_PUBLICATION_FAILED"


def test_lesson_draft_cannot_smuggle_status_or_trust(client: TestClient) -> None:
    response = client.post(
        f"{API}/lessons/candidates",
        json={"draft": draft(lifecycle_status="VERIFIED"), "idempotency_key": "idem_x"},
    )
    assert response.status_code == 422
    assert client.post(f"{API}/lessons/candidates", json={"draft": draft(), "idempotency_key": ""}).status_code == 422


def test_read_lessons_versions_and_listing(client: TestClient) -> None:
    record = publish(client)
    lesson_id = record["lesson_id"]
    got = client.get(f"{API}/lessons/{lesson_id}").json()
    assert got["record"]["lesson_id"] == lesson_id and got["memory_tier"] == "SHARED"

    v2 = client.post(
        f"{API}/lessons/{lesson_id}/versions",
        json={"draft": draft(title="Revised title"), "idempotency_key": "v2", "expected_current_version": 1},
    )
    assert v2.status_code == 201 and v2.json()["record"]["version"] == 2
    stale = client.post(
        f"{API}/lessons/{lesson_id}/versions",
        json={"draft": draft(title="Third title"), "idempotency_key": "v3", "expected_current_version": 1},
    )
    assert stale.status_code == 409

    assert client.get(f"{API}/lessons/{lesson_id}", params={"version": 1}).json()["record"]["version"] == 1
    assert client.get(f"{API}/lessons/{lesson_id}").json()["record"]["version"] == 2
    history = client.get(f"{API}/lessons/{lesson_id}/versions").json()
    assert [v["version"] for v in history["versions"]] == [1, 2]

    listing = client.get(f"{API}/lessons").json()
    assert listing["count"] == 1 and listing["lessons"][0]["record"]["version"] == 2
    assert client.get(f"{API}/lessons", params={"lifecycle_status": "VERIFIED"}).json()["count"] == 0
    assert client.get(f"{API}/lessons", params={"memory_tier": "REFERENCE"}).json()["count"] == 0
    assert client.get(f"{API}/lessons", params={"lifecycle_status": "NOPE"}).status_code == 422
    assert client.get(f"{API}/lessons", params={"limit": 0}).status_code == 422


def test_unknown_lesson_and_bad_ids(client: TestClient) -> None:
    missing = client.get(f"{API}/lessons/lesson_missing")
    assert missing.status_code == 404
    assert error(missing)["message"] == "Lesson was not found in collective memory."
    assert client.get(f"{API}/lessons/bad%20id").status_code == 422
    assert client.get(f"{API}/lessons/lesson_missing", params={"version": 0}).status_code == 422
    for path in ("trust", "lifecycle", "outcomes", "versions"):
        assert client.get(f"{API}/lessons/lesson_missing/{path}").status_code == 404, path


# ------------------------------------------------------------- lifecycle
def test_verification_report_and_manual_transitions(client: TestClient) -> None:
    record = publish(client)
    lesson_id = record["lesson_id"]
    verified = verify(client, record)
    assert verified["lifecycle_status"] == "VERIFIED" and verified["verification_id"] == "ver_api_001"

    mismatched = make_report(LessonRecord.model_validate(record), verification_id="ver_api_002", version=7)
    bad = client.post(f"{API}/verification-reports", json=mismatched.model_dump(mode="json"))
    assert bad.status_code == 409 and error(bad)["code"] == "VERIFICATION_SCOPE_MISMATCH"

    invalid = client.post(
        f"{API}/lessons/{lesson_id}/versions/1/transition", json={"to_status": "CANDIDATE", "reason": "nope"}
    )
    assert invalid.status_code == 409 and error(invalid)["code"] == "INVALID_STATE_TRANSITION"
    no_reason = client.post(f"{API}/lessons/{lesson_id}/versions/1/transition", json={"to_status": "NEEDS_REVIEW"})
    assert no_reason.status_code == 422
    moved = client.post(
        f"{API}/lessons/{lesson_id}/versions/1/transition",
        json={"to_status": "NEEDS_REVIEW", "reason": "Outcome failures", "expected_status": "VERIFIED", "actor": "reviewer_1"},
    )
    assert moved.status_code == 200 and moved.json()["lifecycle_status"] == "NEEDS_REVIEW"

    history = client.get(f"{API}/lessons/{lesson_id}/lifecycle").json()
    assert [(e["from_status"], e["to_status"]) for e in history["events"]] == [
        ("CANDIDATE", "VERIFIED"),
        ("VERIFIED", "NEEDS_REVIEW"),
    ]
    assert history["events"][-1]["actor"] == "reviewer_1"


def test_outcomes(client: TestClient) -> None:
    record = publish(client)
    feedback = {**load_fixture("outcome_feedback"), "lesson_id": record["lesson_id"], "lesson_version": 1}
    receipt = client.post(f"{API}/outcomes", json=feedback, headers=AS_BETA)
    assert receipt.status_code == 200
    assert receipt.json()["recorded"] and receipt.json()["memory_mode"] == "LIVE"
    listed = client.get(f"{API}/lessons/{record['lesson_id']}/outcomes", params={"version": 1}).json()
    assert [o["feedback_id"] for o in listed] == [feedback["feedback_id"]]
    wrong_version = client.post(
        f"{API}/outcomes", json={**feedback, "feedback_id": "fb_2", "lesson_version": 9}, headers=AS_BETA
    )
    assert wrong_version.status_code == 404


# ------------------------------------------------------------- retrieval & starter packs
def test_retrieve_and_starter_pack(client: TestClient) -> None:
    record = publish(client)
    verify(client, record)
    query = load_fixture("retrieval_query")
    response = client.post(f"{API}/retrieve", json=query)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["memory_mode"] == "LIVE" and body["is_simulated"] is False
    result = body["results"][0]
    assert result["lesson"]["lesson_id"] == record["lesson_id"]
    assert result["lesson"]["scope_match"] == "COMPATIBLE"
    assert result["limitations"][0].startswith("Trust ")

    task = query["task_context"]
    pack = client.post(f"{API}/starter-packs", json={"agent_id": "agent_beta", "task": task})
    assert pack.status_code == 200, pack.text
    pack_body = pack.json()
    assert pack_body["agent_id"] == "agent_beta"
    assert pack_body["task_context_hash"] == task_context_hash(TaskContext.model_validate(task))
    assert [r["lesson"]["lesson_id"] for r in pack_body["lessons"]] == [record["lesson_id"]]

    assert client.post(f"{API}/retrieve", json={**query, "top_k": 11}).status_code == 422
    assert client.post(f"{API}/starter-packs", json={"agent_id": "bad id", "task": task}).status_code == 422
    assert client.post(f"{API}/starter-packs", json={"agent_id": "agent_beta", "task": task, "extra": 1}).status_code == 422


def test_retrieve_on_empty_memory(client: TestClient) -> None:
    body = client.post(f"{API}/retrieve", json=load_fixture("retrieval_query")).json()
    assert body["results"] == [] and body["total_considered"] == 0


# ------------------------------------------------------------- trust
def test_trust_endpoints(client: TestClient) -> None:
    record = publish(client)
    candidate = client.get(f"{API}/lessons/{record['lesson_id']}/trust").json()
    assert candidate["trust_level"] == "LOW" and candidate["lifecycle_status"] == "CANDIDATE"
    assert "No applied verification report for this lesson version." in candidate["missing_evidence"]
    verify(client, record)
    assessed = client.get(f"{API}/lessons/{record['lesson_id']}/trust", params={"version": 1}).json()
    assert assessed["trust_level"] == "MEDIUM" and assessed["simulated_verification"] is True
    assert assessed["freshness_level"] == "FRESH"
    assert set(assessed["components"]) == {"verification", "provenance", "outcome", "lifecycle_cap"}
    assert assessed["outcomes"]["counts"]["FAILURE"] == 0
    listing = client.get(f"{API}/trust").json()
    assert listing["count"] == 1 and listing["assessments"][0]["lesson_id"] == record["lesson_id"]


# ------------------------------------------------------------- conflicts
def _contradicting(client: TestClient) -> tuple[dict, dict]:
    a = publish(client, "idem_a")
    claims = copy.deepcopy(load_fixture("lesson_draft")["claims"])
    claims[0]["statement"] = (
        "Creating a B-tree index on orders(customer_id) increases the p95 lookup latency of "
        "query_template_orders_lookup on a LARGE read-heavy PostgreSQL table."
    )
    claims[0]["expected_observation"] = "p95 lookup latency increases compared with the unindexed baseline"
    b = publish(client, "idem_b", title="Index orders.customer_id slows lookups", claims=claims)
    return a, b


def test_conflict_detection_listing_and_resolution(client: TestClient, services: MemoryServices) -> None:
    a, b = _contradicting(client)
    detect = client.post(f"{API}/conflicts/detect", json={})
    assert detect.status_code == 200, detect.text
    report = detect.json()
    assert report["scope"] == "all" and report["lessons_checked"] == 2
    assert [c["conflict_type"] for c in report["created"]] == ["CONTRADICTORY_CLAIMS"]
    conflict = report["created"][0]
    assert {v["lesson_id"] for v in conflict["affected_versions"]} == {a["lesson_id"], b["lesson_id"]}
    assert conflict["evidence"]["claim_pairs"][0]["claim_id"] == "claim_001"

    again = client.post(f"{API}/conflicts/detect", json={"lesson_id": b["lesson_id"]}).json()
    assert again["scope"] == "lesson" and again["created"] == []
    assert [c["conflict_id"] for c in again["existing"]] == [conflict["conflict_id"]]

    cid = conflict["conflict_id"]
    assert client.get(f"{API}/conflicts").json()["count"] == 1
    assert client.get(f"{API}/conflicts", params={"lesson_id": a["lesson_id"], "status": "OPEN"}).json()["count"] == 1
    assert client.get(f"{API}/conflicts", params={"conflict_type": "DUPLICATE_LESSON"}).json()["count"] == 0
    assert client.get(f"{API}/conflicts", params={"status": "BOGUS"}).status_code == 422
    assert client.get(f"{API}/conflicts/{cid}").json()["status"] == "OPEN"

    review = client.post(f"{API}/conflicts/{cid}/review", json={"actor": "reviewer_1", "reason": "checking"})
    assert review.status_code == 200 and review.json()["status"] == "UNDER_REVIEW"
    resolved = client.post(
        f"{API}/conflicts/{cid}/resolve",
        json={"resolution": "QUARANTINE_BOTH", "notes": "Both need re-verification.", "actor": "reviewer_1",
              "expected_status": "UNDER_REVIEW"},
    )
    assert resolved.status_code == 200
    out = resolved.json()
    assert (out["status"], out["resolution"], out["resolved_by"]) == ("RESOLVED", "QUARANTINE_BOTH", "reviewer_1")
    # The resolution is recorded only: lessons keep their lifecycle status.
    for lesson in (a, b):
        assert client.get(f"{API}/lessons/{lesson['lesson_id']}").json()["record"]["lifecycle_status"] == "CANDIDATE"

    again_resolve = client.post(f"{API}/conflicts/{cid}/resolve", json={"resolution": "PREFER_OTHER", "notes": "x"})
    assert again_resolve.status_code == 409 and error(again_resolve)["code"] == "INVALID_STATE_TRANSITION"
    reopened = client.post(f"{API}/conflicts/{cid}/reopen", json={"reason": "New evidence"})
    assert reopened.json()["status"] == "OPEN" and reopened.json()["resolution"] is None
    dismissed = client.post(f"{API}/conflicts/{cid}/dismiss", json={"notes": "False positive."})
    assert dismissed.json()["status"] == "DISMISSED" and dismissed.json()["resolution"] == "FALSE_POSITIVE"

    history = client.get(f"{API}/conflicts/{cid}/history").json()
    assert [e["event_type"] for e in history["events"]] == [
        "CONFLICT_DETECTED",
        "CONFLICT_STATUS_CHANGED",
        "CONFLICT_RESOLVED",
        "CONFLICT_STATUS_CHANGED",
        "CONFLICT_RESOLVED",
    ]


def test_conflict_request_validation(client: TestClient) -> None:
    a, _ = _contradicting(client)
    cid = client.post(f"{API}/conflicts/detect", json={}).json()["created"][0]["conflict_id"]
    assert client.post(f"{API}/conflicts/detect", json={"version": 1}).status_code == 422
    assert client.post(f"{API}/conflicts/detect", json={"lesson_id": "lesson_missing"}).status_code == 404
    fp = client.post(f"{API}/conflicts/{cid}/resolve", json={"resolution": "FALSE_POSITIVE", "notes": "use dismiss"})
    assert fp.status_code == 422 and error(fp)["code"] == "VALIDATION_ERROR"
    assert client.post(f"{API}/conflicts/{cid}/resolve", json={"resolution": "NOPE", "notes": "x"}).status_code == 422
    assert client.post(f"{API}/conflicts/{cid}/resolve", json={"resolution": "PREFER_OTHER"}).status_code == 422
    assert client.post(f"{API}/conflicts/{cid}/reopen", json={"reason": "already open"}).status_code == 409
    assert client.get(f"{API}/conflicts/conflict_missing").status_code == 404
    assert client.get(f"{API}/conflicts/conflict_missing/history").status_code == 404
    assert client.post(f"{API}/conflicts/conflict_missing/review", json={}).status_code == 404


# ------------------------------------------------------------- audit
def test_audit_endpoints_and_correlation_ids(client: TestClient) -> None:
    response = client.post(
        f"{API}/lessons/candidates",
        json={"draft": draft(), "idempotency_key": "idem_corr"},
        headers={"X-Correlation-ID": "corr_api_test_001"},
    )
    lesson_id = response.json()["record"]["lesson_id"]
    assert response.headers["x-correlation-id"] == "corr_api_test_001"
    events = client.get(f"{API}/audit/lessons/{lesson_id}").json()
    assert events["count"] >= 1
    published = events["events"][0]
    assert published["event_type"] == "CANDIDATE_PUBLISHED"
    assert published["correlation_id"] == "corr_api_test_001"
    assert client.get(f"{API}/audit/lessons/{lesson_id}", params={"limit": 1}).json()["count"] == 1

    entity = client.get(f"{API}/audit/LESSON/{lesson_id}").json()
    assert entity["entity_type"] == "LESSON"
    assert client.get(f"{API}/audit/NOT_A_TYPE/x").status_code == 422
    private = client.get(f"{API}/audit/EPISODE/exp_001")
    assert private.status_code == 422  # private episodes are not exposed through shared audit
    assert client.get(f"{API}/audit/lessons/lesson_missing").status_code == 404


# ------------------------------------------------------------- error mapping
def test_storage_busy_maps_to_retryable_503(
    client: TestClient, services: MemoryServices, monkeypatch: pytest.MonkeyPatch
) -> None:
    def busy(*_args: Any, **_kwargs: Any):
        raise MemoryDatabaseBusyError("Collective memory database is busy; retry the request.")

    monkeypatch.setattr(services.retrieval, "retrieve_lessons", busy)
    response = client.post(f"{API}/retrieve", json=load_fixture("retrieval_query"))
    assert response.status_code == 503
    err = error(response)
    assert err["code"] == "MEMORY_DEPENDENCY_UNAVAILABLE" and err["retryable"] is True
    assert err["stage"] == "MEMORY_STORAGE"


def test_unexpected_errors_stay_opaque(
    client: TestClient, services: MemoryServices, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_args: Any, **_kwargs: Any):
        raise RuntimeError("SELECT secret FROM somewhere")

    monkeypatch.setattr(services.trust, "assess_page", boom)
    response = TestClient(
        client.app, raise_server_exceptions=False, headers={"Authorization": f"Bearer {OPERATOR_TOKEN}"}
    ).get(f"{API}/trust")
    assert response.status_code == 500
    err = error(response)
    assert err["code"] == "INTERNAL_ERROR" and "SELECT" not in err["message"]


# ------------------------------------------------------------- regressions (API audit findings)
def test_review_and_reopen_pass_correlation_ids_to_audit(client: TestClient) -> None:
    _contradicting(client)
    cid = client.post(f"{API}/conflicts/detect", json={}).json()["created"][0]["conflict_id"]
    client.post(f"{API}/conflicts/{cid}/review", json={}, headers={"X-Correlation-ID": "corr_review_api"})
    client.post(f"{API}/conflicts/{cid}/resolve", json={"resolution": "PREFER_PRIMARY", "notes": "n"},
                headers={"X-Correlation-ID": "corr_resolve_api"})
    client.post(f"{API}/conflicts/{cid}/reopen", json={"reason": "r"}, headers={"X-Correlation-ID": "corr_reopen_api"})
    events = client.get(f"{API}/conflicts/{cid}/history").json()["events"]
    assert [e["correlation_id"] for e in events[1:]] == ["corr_review_api", "corr_resolve_api", "corr_reopen_api"]


def test_current_only_listing_respects_limit_after_filtering(client: TestClient) -> None:
    a, b = _contradicting(client)
    current_id = client.post(f"{API}/conflicts/detect", json={}).json()["created"][0]["conflict_id"]
    # A third lesson contradicts A too; its conflict is newer and then becomes stale.
    claims = copy.deepcopy(load_fixture("lesson_draft")["claims"])
    claims[0]["statement"] = (
        "Creating a B-tree index on orders(customer_id) increases the p95 lookup latency of "
        "query_template_orders_lookup on a LARGE read-heavy PostgreSQL table."
    )
    claims[0]["expected_observation"] = "p95 lookup latency increases compared with the unindexed baseline"
    c = publish(client, "idem_c", title="Index orders.customer_id hurts lookups", claims=claims)
    stale = client.post(f"{API}/conflicts/detect", json={"lesson_id": c["lesson_id"]}).json()["created"]
    assert stale
    client.post(
        f"{API}/lessons/{c['lesson_id']}/versions",
        json={"draft": draft(title="Corrected lesson C"), "idempotency_key": "c_v2", "expected_current_version": 1},
    )
    newest = client.get(f"{API}/conflicts", params={"limit": 1}).json()["conflicts"][0]
    assert newest["is_current"] is False
    listed = client.get(f"{API}/conflicts", params={"current_only": True, "limit": 1}).json()
    assert [x["conflict_id"] for x in listed["conflicts"]] == [current_id]
