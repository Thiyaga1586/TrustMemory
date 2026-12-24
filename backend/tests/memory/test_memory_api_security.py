"""Security tests for the Member 2 memory API: authentication, roles, actor identity, agent isolation."""

from __future__ import annotations

import copy
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.contracts.lessons import LessonRecord
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.memory.api import MemoryApiSecurity, MemoryServices, hash_token
from backend.app.memory.api.security import (
    LOCAL_DEVELOPER,
    MemorySecurityConfigError,
    Role,
)
from backend.app.memory.db import MemoryDatabase
from backend.tests.memory.memory_seed import load_fixture, make_report

API = "/api/v1/memory"
TOKENS = {
    "verifier_m3": "verifier-token-000000000000000000000001",
    "curator_1": "curator-token-0000000000000000000000002",
    "reviewer_1": "reviewer-token-000000000000000000000003",
    "auditor_1": "auditor-token-0000000000000000000000004",
    "admin_1": "admin-token-000000000000000000000000005",
    "agent_alpha": "agent-alpha-token-0000000000000000000006",
    "agent_beta": "agent-beta-token-00000000000000000000007",
}
ROLES = {
    "verifier_m3": ["verifier"],
    "curator_1": ["curator"],
    "reviewer_1": ["conflict_reviewer"],
    "auditor_1": ["auditor"],
    "admin_1": ["admin"],
    "agent_alpha": ["agent"],
    "agent_beta": ["agent"],
}


def security(*, accept_simulated_reports: bool = False, mode: str = "required") -> MemoryApiSecurity:
    keys = []
    for principal, token in TOKENS.items():
        entry: dict[str, Any] = {"principal": principal, "roles": ROLES[principal]}
        if principal.startswith("agent_"):
            entry["agent_id"] = principal
        # Mix plaintext and hashed configuration.
        if principal in ("verifier_m3", "agent_alpha"):
            entry["token_sha256"] = hash_token(token)
        else:
            entry["token"] = token
        keys.append(entry)
    return MemoryApiSecurity.build(mode=mode, accept_simulated_reports=accept_simulated_reports, keys=keys)


def as_(principal: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKENS[principal]}"}


@pytest.fixture
def services(memory_db: MemoryDatabase) -> MemoryServices:
    return MemoryServices.from_database(memory_db)


def make_client(services: MemoryServices, sec: MemoryApiSecurity) -> TestClient:
    app = create_app(Settings.from_env({}), configure_logs=False)
    app.state.memory_services = services
    app.state.memory_security = sec
    return TestClient(app)


@pytest.fixture
def client(services: MemoryServices) -> TestClient:
    return make_client(services, security())


def err(response) -> dict[str, Any]:
    body = response.json()
    assert body["correlation_id"] == response.headers["x-correlation-id"]
    return body["error"]


def publish(client: TestClient, key: str = "idem_1", principal: str = "agent_alpha", **changes: Any) -> dict:
    draft = {**copy.deepcopy(load_fixture("lesson_draft")), **changes}
    response = client.post(f"{API}/lessons/candidates", json={"draft": draft, "idempotency_key": key}, headers=as_(principal))
    assert response.status_code in (200, 201), response.text
    return response.json()["record"]


def report_json(record: dict, *, vid: str = "ver_sec_001", live: bool = True, **kwargs: Any) -> dict:
    return make_report(LessonRecord.model_validate(record), verification_id=vid, live=live, **kwargs).model_dump(mode="json")


def contradicting_pair(client: TestClient) -> str:
    publish(client, "idem_a")
    draft = copy.deepcopy(load_fixture("lesson_draft"))
    draft["title"] = "Index orders.customer_id slows lookups"
    draft["claims"][0]["statement"] = draft["claims"][0]["statement"].replace("reduces", "increases")
    draft["claims"][0]["expected_observation"] = "p95 lookup latency increases compared with the unindexed baseline"
    client.post(f"{API}/lessons/candidates", json={"draft": draft, "idempotency_key": "idem_b"}, headers=as_("agent_alpha"))
    created = client.post(f"{API}/conflicts/detect", json={}, headers=as_("reviewer_1")).json()["created"]
    return created[0]["conflict_id"]


def lesson_audit_actors(client: TestClient, lesson_id: str) -> list[tuple[str, str]]:
    events = client.get(f"{API}/audit/lessons/{lesson_id}", headers=as_("auditor_1")).json()["events"]
    return [(e["event_type"], e["actor"]) for e in events]


# ------------------------------------------------------------------ authentication
def _all_memory_operations(client: TestClient) -> list[tuple[str, str]]:
    paths = client.get("/openapi.json").json()["paths"]
    ops = []
    for path, methods in paths.items():
        if not path.startswith(API):
            continue
        concrete = path.replace("{entity_type}", "LESSON")
        concrete = re.sub(r"\{version\}", "1", concrete)
        concrete = re.sub(r"\{[a-z_]+\}", "some_id", concrete)
        ops += [(method.upper(), concrete) for method in methods]
    return ops


def test_every_memory_endpoint_requires_authentication(client: TestClient) -> None:
    ops = _all_memory_operations(client)
    assert len(ops) == 30  # 28 + GET /explorer/lessons + GET /whoami
    for method, path in ops:
        response = client.request(method, path, json={} if method == "POST" else None)
        assert response.status_code == 401, (method, path, response.text)
        error = err(response)
        assert error["stage"] == "AUTHENTICATION" and error["code"] == "INVALID_REQUEST"


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer not-a-real-token-but-long-enough-000000"},
        {"Authorization": f"Basic {TOKENS['admin_1']}"},
        {"Authorization": "Bearer "},
        {"X-API-Key": "wrong-key"},
    ],
)
def test_invalid_credentials_are_rejected(client: TestClient, headers: dict[str, str]) -> None:
    response = client.get(f"{API}/status", headers=headers)
    assert response.status_code == 401
    assert TOKENS["admin_1"] not in response.text  # credentials are never echoed


def test_bearer_and_api_key_headers_both_work(client: TestClient) -> None:
    assert client.get(f"{API}/status", headers=as_("verifier_m3")).status_code == 200  # hashed key
    assert client.get(f"{API}/status", headers={"X-API-Key": TOKENS["curator_1"]}).status_code == 200


def test_required_mode_without_keys_denies_everything(services: MemoryServices) -> None:
    denied = make_client(services, MemoryApiSecurity.build())
    assert denied.get(f"{API}/status", headers=as_("admin_1")).status_code == 401


def test_member1_routes_are_not_affected_by_memory_auth(client: TestClient) -> None:
    assert client.get("/health").status_code == 200
    assert client.get("/api/v1/agents").status_code == 200


# ------------------------------------------------------------------ protected operations (roles)
def test_verification_reports_require_verifier(client: TestClient) -> None:
    record = publish(client)
    for principal in ("agent_alpha", "curator_1", "reviewer_1", "auditor_1"):
        response = client.post(f"{API}/verification-reports", json=report_json(record), headers=as_(principal))
        assert response.status_code == 403, principal
        assert err(response)["code"] == "ACTION_NOT_PERMITTED"
    assert client.get(f"{API}/lessons/{record['lesson_id']}", headers=as_("agent_alpha")).json()["record"][
        "lifecycle_status"
    ] == "CANDIDATE"
    ok = client.post(f"{API}/verification-reports", json=report_json(record), headers=as_("verifier_m3"))
    assert ok.status_code == 200 and ok.json()["lifecycle_status"] == "VERIFIED"
    assert ("VERIFICATION_APPLIED", "verifier_m3") in lesson_audit_actors(client, record["lesson_id"])


def test_simulated_reports_are_refused_over_http_by_default(client: TestClient) -> None:
    record = publish(client)
    forged = client.post(
        f"{API}/verification-reports", json=report_json(record, live=False), headers=as_("verifier_m3")
    )
    assert forged.status_code == 409 and err(forged)["code"] == "VERIFICATION_FAILED"
    assert client.get(f"{API}/lessons/{record['lesson_id']}", headers=as_("verifier_m3")).json()["record"][
        "lifecycle_status"
    ] == "CANDIDATE"
    rejected = client.get(f"{API}/audit/VERIFICATION/ver_sec_001", headers=as_("auditor_1")).json()["events"]
    assert [(e["event_type"], e["actor"]) for e in rejected] == [("VERIFICATION_REJECTED", "verifier_m3")]


def test_simulated_reports_can_be_enabled_for_local_development(services: MemoryServices) -> None:
    dev = make_client(services, security(accept_simulated_reports=True))
    record = publish(dev)
    applied = dev.post(f"{API}/verification-reports", json=report_json(record, live=False), headers=as_("verifier_m3"))
    assert applied.status_code == 200 and applied.json()["lifecycle_status"] == "VERIFIED"


def test_manual_lifecycle_changes_require_curator(client: TestClient) -> None:
    record = publish(client)
    path = f"{API}/lessons/{record['lesson_id']}/versions/1/transition"
    body = {"to_status": "NEEDS_REVIEW", "reason": "suspicious"}
    for principal in ("agent_alpha", "verifier_m3", "reviewer_1", "auditor_1"):
        assert client.post(path, json=body, headers=as_(principal)).status_code == 403, principal
    moved = client.post(path, json=body, headers=as_("curator_1"))
    assert moved.status_code == 200 and moved.json()["lifecycle_status"] == "NEEDS_REVIEW"
    assert ("LIFECYCLE_TRANSITION", "curator_1") in lesson_audit_actors(client, record["lesson_id"])
    assert client.post(path, json={"to_status": "QUARANTINED", "reason": "x"}, headers=as_("admin_1")).status_code == 200


def test_new_versions_and_reference_tier_require_curator(client: TestClient) -> None:
    record = publish(client)
    body = {"draft": {**load_fixture("lesson_draft"), "title": "Revised"}, "idempotency_key": "v2",
            "expected_current_version": 1}
    assert client.post(f"{API}/lessons/{record['lesson_id']}/versions", json=body, headers=as_("agent_alpha")).status_code == 403
    assert client.post(f"{API}/lessons/{record['lesson_id']}/versions", json=body, headers=as_("curator_1")).status_code == 201
    reference = {"draft": load_fixture("lesson_draft"), "idempotency_key": "ref", "memory_tier": "REFERENCE"}
    assert client.post(f"{API}/lessons/candidates", json=reference, headers=as_("agent_alpha")).status_code == 403
    assert client.post(f"{API}/lessons/candidates", json=reference, headers=as_("curator_1")).status_code == 201


def test_conflict_operations_require_conflict_reviewer(client: TestClient) -> None:
    assert client.post(f"{API}/conflicts/detect", json={}, headers=as_("agent_alpha")).status_code == 403
    cid = contradicting_pair(client)
    for principal in ("agent_alpha", "curator_1", "verifier_m3", "auditor_1"):
        headers = as_(principal)
        assert client.post(f"{API}/conflicts/{cid}/review", json={}, headers=headers).status_code == 403
        assert client.post(f"{API}/conflicts/{cid}/resolve", json={"resolution": "PREFER_PRIMARY", "notes": "n"},
                           headers=headers).status_code == 403
        assert client.post(f"{API}/conflicts/{cid}/dismiss", json={"notes": "n"}, headers=headers).status_code == 403
    assert client.get(f"{API}/conflicts/{cid}", headers=as_("agent_alpha")).json()["status"] == "OPEN"  # untouched
    resolved = client.post(f"{API}/conflicts/{cid}/resolve", json={"resolution": "PREFER_PRIMARY", "notes": "n"},
                           headers=as_("reviewer_1"))
    assert resolved.status_code == 200 and resolved.json()["resolved_by"] == "reviewer_1"
    assert client.post(f"{API}/conflicts/{cid}/reopen", json={"reason": "r"}, headers=as_("agent_alpha")).status_code == 403
    reopened = client.post(f"{API}/conflicts/{cid}/reopen", json={"reason": "r"}, headers=as_("reviewer_1"))
    assert reopened.status_code == 200
    history = client.get(f"{API}/conflicts/{cid}/history", headers=as_("reviewer_1")).json()["events"]
    assert [e["actor"] for e in history] == ["reviewer_1"] * 3  # detected, resolved, reopened


def test_audit_endpoints_require_auditor(client: TestClient) -> None:
    record = publish(client)
    cid = contradicting_pair(client)
    for principal in ("agent_alpha", "verifier_m3", "curator_1"):
        assert client.get(f"{API}/audit/lessons/{record['lesson_id']}", headers=as_(principal)).status_code == 403
        assert client.get(f"{API}/audit/LESSON/{record['lesson_id']}", headers=as_(principal)).status_code == 403
        assert client.get(f"{API}/conflicts/{cid}/history", headers=as_(principal)).status_code == 403
    assert client.get(f"{API}/audit/lessons/{record['lesson_id']}", headers=as_("auditor_1")).status_code == 200
    assert client.get(f"{API}/conflicts/{cid}/history", headers=as_("auditor_1")).status_code == 200
    assert client.get(f"{API}/audit/EPISODE/exp_alpha_001", headers=as_("admin_1")).status_code == 422


def test_shared_reads_need_only_authentication(client: TestClient) -> None:
    record = publish(client)
    for path in ("/lessons", f"/lessons/{record['lesson_id']}", f"/lessons/{record['lesson_id']}/trust", "/trust",
                 "/conflicts", f"/lessons/{record['lesson_id']}/lifecycle", "/status"):
        assert client.get(API + path, headers=as_("agent_beta")).status_code == 200, path


# ------------------------------------------------------------------ forged actor identity
@pytest.mark.parametrize("forged", ["member2_memory_service", "curator_1", LOCAL_DEVELOPER])
def test_forged_actor_in_body_is_refused(client: TestClient, forged: str) -> None:
    record = publish(client)
    lesson_id = record["lesson_id"]
    cid = contradicting_pair(client)
    attempts = [
        (f"{API}/lessons/candidates", {"draft": load_fixture("lesson_draft"), "idempotency_key": "f1", "actor": forged},
         "agent_alpha"),
        (f"{API}/lessons/{lesson_id}/versions",
         {"draft": {**load_fixture("lesson_draft"), "title": "Forged revision title"}, "idempotency_key": "f2",
          "expected_current_version": 1, "actor": forged}, "admin_1"),
        (f"{API}/lessons/{lesson_id}/versions/1/transition",
         {"to_status": "NEEDS_REVIEW", "reason": "x", "actor": forged}, "admin_1"),
        (f"{API}/conflicts/detect", {"detected_by": forged}, "reviewer_1"),
        (f"{API}/conflicts/{cid}/review", {"actor": forged}, "reviewer_1"),
        (f"{API}/conflicts/{cid}/resolve", {"resolution": "PREFER_OTHER", "notes": "n", "actor": forged}, "reviewer_1"),
        (f"{API}/conflicts/{cid}/dismiss", {"notes": "n", "actor": forged}, "reviewer_1"),
        (f"{API}/conflicts/{cid}/reopen", {"reason": "n", "actor": forged}, "reviewer_1"),
    ]
    for path, body, principal in attempts:
        if forged == principal:
            continue
        response = client.post(path, json=body, headers=as_(principal))
        assert response.status_code == 403, (path, response.text)
        assert "authenticated principal" in err(response)["message"]
    # Nothing changed.
    assert client.get(f"{API}/lessons/{lesson_id}", headers=as_("agent_alpha")).json()["record"]["version"] == 1
    assert client.get(f"{API}/conflicts/{cid}", headers=as_("agent_alpha")).json()["status"] == "OPEN"
    actors = {actor for _, actor in lesson_audit_actors(client, lesson_id)}
    assert forged not in actors


def test_actor_equal_to_principal_is_accepted(client: TestClient) -> None:
    response = client.post(
        f"{API}/lessons/candidates",
        json={"draft": load_fixture("lesson_draft"), "idempotency_key": "own", "actor": "agent_alpha"},
        headers=as_("agent_alpha"),
    )
    assert response.status_code == 201
    assert lesson_audit_actors(client, response.json()["record"]["lesson_id"]) == [("CANDIDATE_PUBLISHED", "agent_alpha")]


def test_audit_actor_is_always_the_principal(client: TestClient) -> None:
    record = publish(client)  # no actor in body
    client.post(f"{API}/verification-reports", json=report_json(record), headers=as_("verifier_m3"))
    client.post(f"{API}/lessons/{record['lesson_id']}/versions/1/transition",
                json={"to_status": "NEEDS_REVIEW", "reason": "check"}, headers=as_("curator_1"))
    actors = lesson_audit_actors(client, record["lesson_id"])
    assert actors[0] == ("CANDIDATE_PUBLISHED", "agent_alpha")
    assert ("VERIFICATION_APPLIED", "verifier_m3") in actors
    assert actors[-1] == ("LIFECYCLE_TRANSITION", "curator_1")
    assert all(actor != "member2_memory_service" for _, actor in actors)


# ------------------------------------------------------------------ agent isolation
def test_agents_cannot_act_as_other_agents(client: TestClient) -> None:
    experience = load_fixture("experience_record")  # agent_alpha's episode
    assert client.post(f"{API}/episodes", json=experience, headers=as_("agent_beta")).status_code == 403
    assert client.post(f"{API}/episodes", json=experience, headers=as_("agent_alpha")).status_code == 201
    for principal in ("agent_beta", "admin_1", "auditor_1", "curator_1"):
        assert client.get(f"{API}/episodes", params={"agent_id": "agent_alpha"}, headers=as_(principal)).status_code == 403
        assert client.get(f"{API}/episodes/exp_alpha_001", params={"agent_id": "agent_alpha"},
                          headers=as_(principal)).status_code == 403
    forbidden = client.get(f"{API}/episodes", params={"agent_id": "agent_alpha"}, headers=as_("agent_beta"))
    assert "agent_alpha" not in err(forbidden)["message"]

    # Candidates: an agent may only publish drafts whose provenance names itself.
    beta_publish = client.post(f"{API}/lessons/candidates",
                               json={"draft": load_fixture("lesson_draft"), "idempotency_key": "x"},
                               headers=as_("agent_beta"))
    assert beta_publish.status_code == 403

    record = publish(client)
    feedback = {**load_fixture("outcome_feedback"), "lesson_id": record["lesson_id"], "lesson_version": 1}  # agent_beta
    assert client.post(f"{API}/outcomes", json=feedback, headers=as_("agent_alpha")).status_code == 403
    assert client.post(f"{API}/outcomes", json=feedback, headers=as_("curator_1")).status_code == 403
    assert client.post(f"{API}/outcomes", json=feedback, headers=as_("agent_beta")).status_code == 200

    query = load_fixture("retrieval_query")  # agent_beta
    task = query["task_context"]
    assert client.post(f"{API}/retrieve", json=query, headers=as_("agent_alpha")).status_code == 403
    assert client.post(f"{API}/retrieve", json=query, headers=as_("agent_beta")).status_code == 200
    assert client.post(f"{API}/retrieve", json=query, headers=as_("curator_1")).status_code == 200  # operator
    pack = {"agent_id": "agent_beta", "task": task}
    assert client.post(f"{API}/starter-packs", json=pack, headers=as_("agent_alpha")).status_code == 403
    assert client.post(f"{API}/starter-packs", json=pack, headers=as_("agent_beta")).status_code == 200


# ------------------------------------------------------------------ configuration
def _env(**values: str) -> dict[str, str]:
    return {"APP_ENV": "development", **values}


def test_config_from_env_parses_principals() -> None:
    import json

    keys = json.dumps([
        {"principal": "verifier_m3", "roles": ["verifier"], "token_sha256": hash_token(TOKENS["verifier_m3"])},
        {"principal": "agent_beta", "roles": ["agent"], "agent_id": "agent_beta", "token": TOKENS["agent_beta"]},
    ])
    sec = MemoryApiSecurity.from_env(_env(MEMORY_API_KEYS=keys))
    assert sec.mode == "required" and sec.accept_simulated_reports is False and sec.principal_count == 2
    principal = sec.authenticate(TOKENS["agent_beta"])
    assert (principal.principal_id, principal.agent_id, principal.roles) == ("agent_beta", "agent_beta", frozenset({Role.AGENT}))
    assert "token" not in repr(sec).lower() or "_principals" not in repr(sec)


@pytest.mark.parametrize(
    "env",
    [
        _env(MEMORY_API_AUTH_MODE="sometimes"),
        {"APP_ENV": "production", "MEMORY_API_AUTH_MODE": "disabled"},
        _env(MEMORY_API_KEYS="not json"),
        _env(MEMORY_API_KEYS='{"principal": "x"}'),
        _env(MEMORY_API_KEYS='[{"principal": "x", "roles": ["agent"], "token": "' + "t" * 40 + '"}]'),  # no agent_id
        _env(MEMORY_API_KEYS='[{"principal": "x", "roles": ["root"], "token": "' + "t" * 40 + '"}]'),
        _env(MEMORY_API_KEYS='[{"principal": "x", "roles": ["auditor"], "token": "short"}]'),
        _env(MEMORY_API_KEYS='[{"principal": "x", "roles": [], "token": "' + "t" * 40 + '"}]'),
        _env(MEMORY_API_KEYS='[{"principal": "bad id", "roles": ["auditor"], "token": "' + "t" * 40 + '"}]'),
        _env(MEMORY_API_KEYS='[{"principal": "local_developer", "roles": ["auditor"], "token": "' + "t" * 40 + '"}]'),
        _env(MEMORY_API_KEYS='[{"principal": "x", "roles": ["auditor"]}]'),
        _env(MEMORY_API_KEYS='[{"principal": "x", "roles": ["auditor"], "token_sha256": "abc"}]'),
        _env(MEMORY_API_KEYS='[{"principal": "x", "roles": ["auditor"], "token": "' + "t" * 40 + '", "extra": 1}]'),
        _env(MEMORY_API_KEYS='[{"principal": "x", "roles": ["auditor"], "token": "' + "t" * 40
             + '"}, {"principal": "y", "roles": ["auditor"], "token": "' + "t" * 40 + '"}]'),  # duplicate key
        _env(MEMORY_API_ACCEPT_SIMULATED_REPORTS="maybe"),
    ],
)
def test_invalid_security_config_fails_closed(env: dict[str, str]) -> None:
    with pytest.raises(MemorySecurityConfigError):
        MemoryApiSecurity.from_env(env)


def test_invalid_security_config_returns_503_at_request_time(
    services: MemoryServices, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MEMORY_API_KEYS", "not json")
    app = create_app(Settings.from_env({}), configure_logs=False)
    app.state.memory_services = services
    response = TestClient(app).get(f"{API}/status")
    assert response.status_code == 503 and err(response)["code"] == "MEMORY_DEPENDENCY_UNAVAILABLE"


def test_disabled_mode_for_local_development(services: MemoryServices, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "disabled")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("MEMORY_API_ACCEPT_SIMULATED_REPORTS", "true")
    app = create_app(Settings.from_env({}), configure_logs=False)
    app.state.memory_services = services
    dev = TestClient(app)
    record = dev.post(f"{API}/lessons/candidates", json={"draft": load_fixture("lesson_draft"), "idempotency_key": "d"}).json()["record"]
    assert dev.post(f"{API}/verification-reports", json=report_json(record, live=False)).status_code == 200
    assert dev.post(f"{API}/episodes", json=load_fixture("experience_record")).status_code == 201
    actors = {e["actor"] for e in dev.get(f"{API}/audit/lessons/{record['lesson_id']}").json()["events"]}
    assert actors == {LOCAL_DEVELOPER}
    # Even with auth disabled, a body cannot claim another identity.
    forged = dev.post(f"{API}/lessons/{record['lesson_id']}/versions/1/transition",
                      json={"to_status": "NEEDS_REVIEW", "reason": "x", "actor": "curator_1"})
    assert forged.status_code == 403
