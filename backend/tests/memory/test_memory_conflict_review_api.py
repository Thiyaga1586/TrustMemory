"""API support for the Conflict Review page: /whoami identity and the severity filter."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.tests.memory.test_memory_api_security import (  # noqa: F401 (fixtures)
    API,
    as_,
    client,
    contradicting_pair,
    err,
    make_client,
    security,
    services,
)


def test_whoami_reports_principal_roles_and_permissions(client: TestClient) -> None:
    reviewer = client.get(f"{API}/whoami", headers=as_("reviewer_1")).json()
    assert reviewer == {
        "principal_id": "reviewer_1",
        "roles": ["conflict_reviewer"],
        "agent_id": None,
        "auth_mode": "required",
        "permissions": {
            "review_conflicts": True,
            "read_conflict_history": True,
            "curate_lessons": False,
            "read_audit": False,
        },
    }
    agent = client.get(f"{API}/whoami", headers=as_("agent_alpha")).json()
    assert agent["agent_id"] == "agent_alpha" and agent["permissions"]["review_conflicts"] is False
    auditor = client.get(f"{API}/whoami", headers=as_("auditor_1")).json()["permissions"]
    assert auditor["read_conflict_history"] and not auditor["review_conflicts"]
    admin = client.get(f"{API}/whoami", headers=as_("admin_1")).json()
    assert all(admin["permissions"].values()) and admin["roles"] == ["admin"]
    assert client.get(f"{API}/whoami").status_code == 401
    assert "token" not in str(reviewer)  # credentials are never echoed


def test_whoami_in_disabled_mode_is_the_local_developer(services) -> None:  # noqa: F811
    dev = make_client(services, security(mode="disabled"))
    body = dev.get(f"{API}/whoami").json()
    assert body["principal_id"] == "local_developer" and body["auth_mode"] == "disabled"
    assert all(body["permissions"].values())


def test_conflicts_can_be_filtered_by_severity(client: TestClient) -> None:
    cid = contradicting_pair(client)
    conflict = client.get(f"{API}/conflicts/{cid}", headers=as_("reviewer_1")).json()
    same = client.get(f"{API}/conflicts", params={"severity": conflict["severity"]}, headers=as_("reviewer_1")).json()
    assert [c["conflict_id"] for c in same["conflicts"]] == [cid]
    other = "LOW" if conflict["severity"] != "LOW" else "CRITICAL"
    assert client.get(f"{API}/conflicts", params={"severity": other}, headers=as_("reviewer_1")).json()["count"] == 0
    combined = client.get(
        f"{API}/conflicts",
        params={"severity": conflict["severity"], "status": "OPEN", "conflict_type": conflict["conflict_type"]},
        headers=as_("reviewer_1"),
    ).json()
    assert combined["count"] == 1
    bad = client.get(f"{API}/conflicts", params={"severity": "URGENT"}, headers=as_("reviewer_1"))
    assert bad.status_code == 422 and err(bad)["code"] == "VALIDATION_ERROR"


def test_review_actions_record_the_authenticated_reviewer(client: TestClient) -> None:
    """The flow the page drives: review -> resolve -> reopen -> dismiss, actor always from the key."""
    cid = contradicting_pair(client)
    rev = as_("reviewer_1")
    assert client.post(f"{API}/conflicts/{cid}/review", json={"reason": "Looking"}, headers=rev).json()["status"] == "UNDER_REVIEW"
    stale = client.post(
        f"{API}/conflicts/{cid}/resolve",
        json={"resolution": "PREFER_PRIMARY", "notes": "Primary has live evidence.", "expected_status": "OPEN"},
        headers=rev,
    )
    assert stale.status_code == 409  # the page sends the status it displayed (optimistic concurrency)
    resolved = client.post(
        f"{API}/conflicts/{cid}/resolve",
        json={"resolution": "PREFER_PRIMARY", "notes": "Primary has live evidence.", "expected_status": "UNDER_REVIEW"},
        headers=rev,
    ).json()
    assert resolved["status"] == "RESOLVED" and resolved["resolved_by"] == "reviewer_1"
    assert resolved["resolution_notes"] == "Primary has live evidence."
    assert client.post(f"{API}/conflicts/{cid}/reopen", json={"reason": "New evidence"}, headers=rev).json()["status"] == "OPEN"
    dismissed = client.post(
        f"{API}/conflicts/{cid}/dismiss", json={"notes": "Different fixtures.", "expected_status": "OPEN"}, headers=rev
    ).json()
    assert dismissed["status"] == "DISMISSED" and dismissed["resolution"] == "FALSE_POSITIVE"
    actors = {e["actor"] for e in client.get(f"{API}/conflicts/{cid}/history", headers=rev).json()["events"][1:]}
    assert actors == {"reviewer_1"}
    assert client.post(f"{API}/conflicts/{cid}/reopen", json={"reason": "x"}, headers=as_("curator_1")).status_code == 403
