"""Pagination, bounded limits, batched conflict scans and Settings-driven policy (Member 2)."""

from __future__ import annotations

import copy
import dataclasses
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.retrieval import OutcomeFeedback
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.memory.api import MemoryServices
from backend.app.memory.conflicts import ConflictDetectionService, ConflictRepository, ConflictScanLimits
from backend.app.memory.conflicts import service as conflict_service
from backend.app.memory.db import MemoryConfigurationError, MemoryDatabase, MemoryValidationError
from backend.app.memory.enums import AuditEntityType, ConflictType
from backend.app.memory.lifecycle import OutcomeRepository
from backend.app.memory.repositories import AuditRepository, LessonRepository
from backend.app.memory.repositories._base import page_of, require_limit, require_offset
from backend.app.memory.trust import TrustService
from backend.tests.memory.memory_seed import load_fixture, make_report
from backend.tests.memory.test_memory_api import (
    API,
    AS_ALPHA,
    OPERATOR_TOKEN,
    _contradicting,
    draft,
    publish,
    test_security,
    verify,
)

CUSTOM_POLICY = "verification-policy-2027.1"


# ================================================================== helpers
def copies(lesson_draft: LessonDraft, n: int) -> list[LessonDraft]:
    """``n`` near-identical drafts: every pair is a DUPLICATE_LESSON finding."""
    out = []
    for i in range(n):
        data = copy.deepcopy(lesson_draft.model_dump(mode="json"))
        data["title"] = f"{lesson_draft.title} (copy {i})"
        out.append(LessonDraft.model_validate(data))
    return out


def seed_lessons(repo: LessonRepository, lesson_draft: LessonDraft, n: int) -> list[LessonRecord]:
    return [repo.publish_candidate(d, f"idem_seed_{i:03d}").record for i, d in enumerate(copies(lesson_draft, n))]


def detector_with(memory_db: MemoryDatabase, clock, lesson_repo: LessonRepository, **limits: int):
    return ConflictDetectionService(
        memory_db,
        clock=clock,
        lessons=lesson_repo,
        conflicts=ConflictRepository(memory_db, clock=clock),
        limits=ConflictScanLimits(**limits),
    )


def pair_ids(records) -> list[str]:
    return [r.conflict_id for r in records]


def make_client(services: MemoryServices, settings: Settings | None = None) -> TestClient:
    app = create_app(settings or Settings.from_env({}), configure_logs=False)
    app.state.memory_services = services
    app.state.memory_security = test_security()
    return TestClient(app, headers={"Authorization": f"Bearer {OPERATOR_TOKEN}"})


@pytest.fixture
def services(memory_db: MemoryDatabase) -> MemoryServices:
    return MemoryServices.from_database(memory_db)


@pytest.fixture
def client(services: MemoryServices) -> TestClient:
    return make_client(services)


# ================================================================== paging helpers
def test_page_helpers_validate_and_compute_next_offset() -> None:
    page = page_of([1, 2, 3], limit=2, offset=4)
    assert page.items == [1, 2] and page.has_more and page.next_offset == 6
    last = page_of([1], limit=2, offset=4)
    assert not last.has_more and last.next_offset is None
    for bad in (0, -1, 11, True, "5", None):
        with pytest.raises(MemoryValidationError):
            require_limit(bad, maximum=10)
    for bad in (-1, True, 1.5):
        with pytest.raises(MemoryValidationError):
            require_offset(bad)


def test_pagination_indexes_exist_and_are_used(memory_db: MemoryDatabase) -> None:
    with memory_db.connection() as c:
        names = {row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        assert {"idx_audit_lesson_seq", "idx_outcomes_lesson_created", "idx_conflicts_detected"} <= names
        plan = " ".join(
            str(row[3])
            for row in c.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM audit_events WHERE lesson_id = ? AND event_seq < ? "
                "ORDER BY event_seq DESC LIMIT 5",
                ("lesson_x", 10),
            )
        )
        assert "idx_audit_lesson_seq" in plan and "TEMP B-TREE" not in plan
        plan = " ".join(
            str(row[3])
            for row in c.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM outcomes WHERE lesson_id = ? "
                "ORDER BY created_at, feedback_id LIMIT 5",
                ("lesson_x",),
            )
        )
        assert "idx_outcomes_lesson_created" in plan and "TEMP B-TREE" not in plan


# ================================================================== repositories
def test_audit_keyset_pages_cover_every_event_once(
    memory_db: MemoryDatabase, lesson_repo: LessonRepository, lesson_draft: LessonDraft
) -> None:
    record = lesson_repo.publish_candidate(lesson_draft, "idem_audit").record
    for i in range(2, 7):
        data = lesson_draft.model_dump(mode="json")
        data["title"] = f"{lesson_draft.title} v{i}"
        lesson_repo.create_version(
            record.lesson_id, LessonDraft.model_validate(data), idempotency_key=f"v{i}", expected_current_version=i - 1
        )
    audit = AuditRepository(memory_db)
    everything = audit.events_for_lesson(record.lesson_id)
    assert len(everything) >= 6

    seen, before, pages = [], None, 0
    for _guard in range(50):  # bounded: a paging bug must fail, not loop forever
        page = audit.page_for_lesson(record.lesson_id, limit=2, before_seq=before)
        assert len(page.events) <= 2
        assert [e.event_seq for e in page.events] == sorted(e.event_seq for e in page.events)  # chronological
        seen = page.events + seen
        pages += 1
        if not page.has_more:
            assert page.next_before_seq is None
            break
        before = page.next_before_seq
    assert [e.event_seq for e in seen] == [e.event_seq for e in everything]
    assert pages == -(-len(everything) // 2)

    latest = audit.page_for_lesson(record.lesson_id, limit=1)
    assert latest.events == everything[-1:] and latest.has_more
    entity = audit.page_for_entity(AuditEntityType.LESSON, record.lesson_id, limit=1000)
    assert entity.events == audit.events_for_entity(AuditEntityType.LESSON, record.lesson_id)
    for kwargs in ({"limit": 0}, {"limit": 1001}, {"before_seq": 0}, {"before_seq": True}):
        with pytest.raises(MemoryValidationError):
            audit.page_for_lesson(record.lesson_id, **kwargs)


def test_outcome_pages_match_full_history(
    memory_db: MemoryDatabase, lesson_repo: LessonRepository, lesson_draft: LessonDraft, clock
) -> None:
    record = lesson_repo.publish_candidate(lesson_draft, "idem_outcomes").record
    outcomes = OutcomeRepository(memory_db, clock=clock)
    base = load_fixture("outcome_feedback")
    for i in range(7):
        outcomes.record_outcome(
            OutcomeFeedback.model_validate(
                {**base, "feedback_id": f"fb_{i:02d}", "run_id": f"run_{i:02d}", "lesson_id": record.lesson_id,
                 "lesson_version": 1}
            )
        )
    full = outcomes.list_outcomes(record.lesson_id)
    pages, offset = [], 0
    for _guard in range(50):  # bounded: a paging bug must fail, not loop forever
        page = outcomes.list_outcomes_page(record.lesson_id, limit=3, offset=offset)
        pages += page.items
        if page.next_offset is None:
            break
        offset = page.next_offset
    assert [o.feedback_id for o in pages] == [o.feedback_id for o in full]
    assert outcomes.list_outcomes_page(record.lesson_id, version=2).items == []
    with pytest.raises(MemoryValidationError):
        outcomes.list_outcomes_page(record.lesson_id, limit=501)


def test_trust_page_assesses_only_the_requested_lessons(
    memory_db: MemoryDatabase, lesson_repo: LessonRepository, lesson_draft: LessonDraft, clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed_lessons(lesson_repo, lesson_draft, 5)
    trust = TrustService(memory_db, clock=clock, lessons=lesson_repo)
    every = [(a.lesson_id, a.version) for a in trust.assess_all()]

    calls = []
    original = trust.gather_inputs
    monkeypatch.setattr(trust, "gather_inputs", lambda c, record: calls.append(record.lesson_id) or original(c, record))
    first = trust.assess_page(limit=2)
    assert len(calls) == 2 and first.has_more and first.next_offset == 2
    rest = trust.assess_page(limit=2, offset=2).items + trust.assess_page(limit=2, offset=4).items
    assert [(a.lesson_id, a.version) for a in first.items + rest] == every
    assert not trust.assess_page(limit=2, offset=4).has_more
    with pytest.raises(MemoryValidationError):
        trust.assess_page(limit=101)


def test_version_history_page_reports_total(lesson_repo: LessonRepository, lesson_draft: LessonDraft) -> None:
    record = lesson_repo.publish_candidate(lesson_draft, "idem_hist").record
    for i in range(2, 5):
        data = lesson_draft.model_dump(mode="json")
        data["title"] = f"{lesson_draft.title} v{i}"
        lesson_repo.create_version(
            record.lesson_id, LessonDraft.model_validate(data), idempotency_key=f"h{i}", expected_current_version=i - 1
        )
    page, total = lesson_repo.get_lesson_history_page(record.lesson_id, limit=3)
    assert total == 4 and [r.version for r in page.items] == [1, 2, 3] and page.next_offset == 3
    page, _ = lesson_repo.get_lesson_history_page(record.lesson_id, limit=3, offset=3)
    assert [r.version for r in page.items] == [4] and not page.has_more
    with pytest.raises(MemoryValidationError):
        lesson_repo.get_lesson_history_page(record.lesson_id, limit=201)


# ================================================================== scan limits
def test_scan_limits_validation_and_environment() -> None:
    assert ConflictScanLimits.from_env({}) == ConflictScanLimits()
    limits = ConflictScanLimits.from_env(
        {"MEMORY_CONFLICT_SCAN_MAX_LESSONS": "10", "MEMORY_CONFLICT_SCAN_BATCH_SIZE": " 5 ",
         "MEMORY_CONFLICT_SCAN_MAX_PAIRS": "100", "MEMORY_CONFLICT_REPORT_MAX_ITEMS": "7"}
    )
    assert (limits.max_lessons, limits.batch_size, limits.max_pairs, limits.max_report_items) == (10, 5, 100, 7)
    for env in (
        {"MEMORY_CONFLICT_SCAN_BATCH_SIZE": "0"},
        {"MEMORY_CONFLICT_SCAN_BATCH_SIZE": "1001"},
        {"MEMORY_CONFLICT_SCAN_MAX_LESSONS": "many"},
        {"MEMORY_CONFLICT_SCAN_MAX_PAIRS": "-3"},
        {"MEMORY_CONFLICT_REPORT_MAX_ITEMS": "1.5"},
    ):
        with pytest.raises(MemoryConfigurationError):
            ConflictScanLimits.from_env(env)
    with pytest.raises(MemoryValidationError):
        ConflictScanLimits(batch_size=0)


def test_windowed_scan_resumes_and_checks_every_pair_once(
    memory_db: MemoryDatabase, clock, lesson_repo: LessonRepository, lesson_draft: LessonDraft
) -> None:
    seed_lessons(lesson_repo, lesson_draft, 5)
    detector = detector_with(memory_db, clock, lesson_repo, max_lessons=2, batch_size=1)
    reports, cursor = [], None
    for _guard in range(50):  # bounded: a paging bug must fail, not loop forever
        report = detector.scan(start_after=cursor)
        reports.append(report)
        if report.complete:
            assert report.next_cursor is None
            break
        cursor = report.next_cursor
    assert [r.lessons_checked for r in reports] == [2, 2, 1]
    assert [r.pairs_compared for r in reports] == [4 + 3, 2 + 1, 0]
    assert [r.batches for r in reports] == [2, 2, 1]
    created = [c for r in reports for c in r.created]
    assert len(created) == 10 == len(set(pair_ids(created)))  # 5 choose 2, none twice
    assert {c.conflict_type for c in created} == {ConflictType.DUPLICATE_LESSON}
    assert detector.scan(start_after=cursor).created == []  # idempotent


def test_scan_pair_budget_stops_at_a_lesson_boundary_but_always_progresses(
    memory_db: MemoryDatabase, clock, lesson_repo: LessonRepository, lesson_draft: LessonDraft
) -> None:
    seed_lessons(lesson_repo, lesson_draft, 5)
    report = detector_with(memory_db, clock, lesson_repo, max_pairs=6).scan()
    assert report.lessons_checked == 1 and report.pairs_compared == 4 and not report.complete
    tiny = detector_with(memory_db, clock, lesson_repo, max_pairs=1).scan()
    assert tiny.lessons_checked == 1 and tiny.pairs_compared == 4  # one lesson is always finished
    assert detector_with(memory_db, clock, lesson_repo).scan(max_lessons=3).lessons_checked == 3
    with pytest.raises(MemoryValidationError):
        detector_with(memory_db, clock, lesson_repo).scan(max_lessons=0)


@pytest.mark.parametrize("batch_size", [1, 2, 3, 50])
def test_batching_does_not_change_findings_or_their_order(
    tmp_path: Path, clock, lesson_draft: LessonDraft, batch_size: int
) -> None:
    from backend.app.memory.db import MemoryDatabaseSettings

    db = MemoryDatabase(MemoryDatabaseSettings(path=tmp_path / f"b{batch_size}.sqlite3"))
    db.initialize()
    repo = LessonRepository(db, clock=clock)
    seed_lessons(repo, lesson_draft, 6)
    report = detector_with(db, clock, repo, batch_size=batch_size).scan_all()
    unbatched = [(c.lesson_id, c.other_lesson_id) for c in report.created]
    assert len(unbatched) == 15 and report.pairs_compared == 15 and report.lessons_checked == 6
    ids = sorted(r.lesson_id for r in repo.list_lessons(limit=200) for r in [r[0]])
    expected = [(a, b) for i, a in enumerate(ids) for b in ids[i + 1 :]]  # nested-loop order
    assert [tuple(sorted(p)) for p in unbatched] == expected


def test_scan_does_not_hold_the_write_lock_while_comparing(
    memory_db: MemoryDatabase, db_path: Path, clock, lesson_repo: LessonRepository, lesson_draft: LessonDraft,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed_lessons(lesson_repo, lesson_draft, 3)
    writes = []
    original = conflict_service.detect_pair

    def probe(left, right):
        other = sqlite3.connect(db_path, timeout=0.05, isolation_level=None)
        try:
            other.execute("BEGIN IMMEDIATE")  # fails with "database is locked" if the scan holds the lock
            other.execute("ROLLBACK")
            writes.append(True)
        finally:
            other.close()
        return original(left, right)

    monkeypatch.setattr(conflict_service, "detect_pair", probe)
    report = detector_with(memory_db, clock, lesson_repo).scan_all()
    assert writes == [True, True, True] and len(report.created) == 3
    assert detector_with(memory_db, clock, lesson_repo).detect_for_lesson(report.created[0].lesson_id).existing


def test_versions_replaced_mid_scan_are_skipped_not_recorded(
    memory_db: MemoryDatabase, clock, lesson_repo: LessonRepository, lesson_draft: LessonDraft,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = seed_lessons(lesson_repo, lesson_draft, 3)
    ordered = sorted(r.lesson_id for r in records)
    replaced = ordered[-1]
    original = conflict_service.detect_pair
    state = {"done": False}

    def concurrent_edit(left, right):
        if not state["done"]:
            state["done"] = True
            data = lesson_draft.model_dump(mode="json")
            data["title"] = f"{lesson_draft.title} (edited mid-scan)"
            lesson_repo.create_version(
                replaced, LessonDraft.model_validate(data), idempotency_key="mid_scan", expected_current_version=1
            )
        return original(left, right)

    monkeypatch.setattr(conflict_service, "detect_pair", concurrent_edit)
    report = detector_with(memory_db, clock, lesson_repo).scan()
    assert report.stale_skipped == 2  # both pairs with the replaced v1
    assert [(c.lesson_id, c.other_lesson_id) for c in report.created] == [(ordered[0], ordered[1])]
    assert all(c.is_current for c in ConflictRepository(memory_db).list_conflicts())

    monkeypatch.setattr(conflict_service, "detect_pair", original)
    again = detector_with(memory_db, clock, lesson_repo).scan()
    assert again.stale_skipped == 0 and len(again.created) == 2  # the next scan covers v2
    assert all(replaced in (c.lesson_id, c.other_lesson_id) for c in again.created)


def test_detect_for_lesson_batches_other_lessons(
    memory_db: MemoryDatabase, clock, lesson_repo: LessonRepository, lesson_draft: LessonDraft
) -> None:
    records = seed_lessons(lesson_repo, lesson_draft, 4)
    report = detector_with(memory_db, clock, lesson_repo, batch_size=1).detect_for_lesson(records[0].lesson_id)
    assert report.pairs_compared == 3 and len(report.created) == 3 and report.superseded_total is None


# ================================================================== HTTP
def test_trust_endpoint_paginates(client: TestClient) -> None:
    for i in range(3):
        publish(client, f"idem_t{i}", title=f"Index orders.customer_id copy {i}")
    first = client.get(f"{API}/trust", params={"limit": 2}).json()
    assert first["count"] == 2 and first["has_more"] and first["next_offset"] == 2 and first["limit"] == 2
    second = client.get(f"{API}/trust", params={"limit": 2, "offset": first["next_offset"]}).json()
    assert second["count"] == 1 and not second["has_more"] and second["next_offset"] is None
    ids = [a["lesson_id"] for a in first["assessments"] + second["assessments"]]
    assert ids == sorted(ids) and len(set(ids)) == 3
    assert client.get(f"{API}/trust").json()["limit"] == 50
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 1_000_001}):
        assert client.get(f"{API}/trust", params=params).status_code == 422, params


def test_version_history_endpoint_paginates(client: TestClient) -> None:
    record = publish(client)
    for i in range(2, 4):
        response = client.post(
            f"{API}/lessons/{record['lesson_id']}/versions",
            json={
                "draft": draft(title=f"Revision {i} of the index lesson"),
                "idempotency_key": f"rev{i}",
                "expected_current_version": i - 1,
            },
        )
        assert response.status_code == 201, response.text
    page = client.get(f"{API}/lessons/{record['lesson_id']}/versions", params={"limit": 2}).json()
    assert [v["version"] for v in page["versions"]] == [1, 2]
    assert page["total"] == 3 and page["count"] == 2 and page["has_more"] and page["next_offset"] == 2
    rest = client.get(f"{API}/lessons/{record['lesson_id']}/versions", params={"offset": 2}).json()
    assert [v["version"] for v in rest["versions"]] == [3] and not rest["has_more"]
    assert client.get(f"{API}/lessons/{record['lesson_id']}/versions", params={"limit": 201}).status_code == 422


def test_outcomes_endpoint_paginates_with_headers(client: TestClient) -> None:
    record = publish(client)
    base = {**load_fixture("outcome_feedback"), "lesson_id": record["lesson_id"], "lesson_version": 1}
    for i in range(3):
        body = {**base, "feedback_id": f"fb_page_{i}", "run_id": f"run_page_{i}"}
        assert client.post(f"{API}/outcomes", json=body, headers={"Authorization": "Bearer "
                           "test-agent-beta-token-0123456789abcd"}).status_code == 200
    url = f"{API}/lessons/{record['lesson_id']}/outcomes"
    first = client.get(url, params={"limit": 2})
    assert isinstance(first.json(), list) and len(first.json()) == 2  # body shape unchanged
    assert first.headers["x-has-more"] == "true" and first.headers["x-next-offset"] == "2"
    last = client.get(url, params={"limit": 2, "offset": 2})
    assert len(last.json()) == 1 and last.headers["x-has-more"] == "false" and "x-next-offset" not in last.headers
    assert client.get(url, params={"limit": 501}).status_code == 422


def test_audit_endpoints_page_backwards_with_before_seq(client: TestClient) -> None:
    record = publish(client)
    verify(client, record)
    lesson_id = record["lesson_id"]
    full = client.get(f"{API}/audit/lessons/{lesson_id}").json()
    assert full["count"] >= 3 and not full["has_more"] and full["limit"] == 200

    seen, before = [], None
    for _guard in range(50):  # bounded: a paging bug must fail, not loop forever
        params = {"limit": 1} if before is None else {"limit": 1, "before_seq": before}
        page = client.get(f"{API}/audit/lessons/{lesson_id}", params=params).json()
        seen = page["events"] + seen
        if not page["has_more"]:
            break
        before = page["next_before_seq"]
        assert before == page["events"][0]["event_seq"]
    assert [e["event_seq"] for e in seen] == [e["event_seq"] for e in full["events"]]

    entity = client.get(f"{API}/audit/LESSON_VERSION/{lesson_id}", params={"limit": 1}).json()
    assert entity["count"] == 1 and entity["entity_type"] == "LESSON_VERSION" and entity["has_more"]
    lifecycle = client.get(f"{API}/lessons/{lesson_id}/lifecycle", params={"limit": 1}).json()
    assert lifecycle["count"] == 1 and lifecycle["events"][0]["to_status"] == "VERIFIED"
    for params in ({"limit": 1001}, {"before_seq": 0}, {"limit": 0}):
        assert client.get(f"{API}/audit/lessons/{lesson_id}", params=params).status_code == 422
        assert client.get(f"{API}/lessons/{lesson_id}/lifecycle", params=params).status_code == 422


def test_conflict_listing_history_and_bounded_scan(client: TestClient) -> None:
    _contradicting(client)
    publish(client, "idem_c", title="Index orders.customer_id copy for paging")
    first = client.post(f"{API}/conflicts/detect", json={"max_lessons": 1}).json()
    assert first["scope"] == "all" and first["lessons_checked"] == 1 and not first["complete"]
    assert first["next_cursor"] and first["pairs_compared"] == 2 and first["batches"] == 1
    rest = client.post(f"{API}/conflicts/detect", json={"start_after": first["next_cursor"]}).json()
    assert rest["complete"] and rest["next_cursor"] is None and rest["lessons_checked"] == 2
    assert rest["created_count"] == len(rest["created"]) and not rest["truncated"]

    total = client.get(f"{API}/conflicts").json()["count"]
    assert total == first["created_count"] + rest["created_count"] >= 2
    page = client.get(f"{API}/conflicts", params={"limit": 1}).json()
    assert page["count"] == 1 and page["has_more"] and page["next_offset"] == 1
    tail = client.get(f"{API}/conflicts", params={"limit": 1000, "offset": 1}).json()
    assert tail["count"] == total - 1 and not tail["has_more"]
    assert client.get(f"{API}/conflicts", params={"limit": 1001}).status_code == 422

    cid = page["conflicts"][0]["conflict_id"]
    client.post(f"{API}/conflicts/{cid}/review", json={"reason": "checking"})
    history = client.get(f"{API}/conflicts/{cid}/history", params={"limit": 1}).json()
    assert history["count"] == 1 and history["has_more"] and history["events"][0]["event_type"] == "CONFLICT_STATUS_CHANGED"
    older = client.get(f"{API}/conflicts/{cid}/history", params={"before_seq": history["next_before_seq"]}).json()
    assert [e["event_type"] for e in older["events"]] == ["CONFLICT_DETECTED"]

    assert client.post(f"{API}/conflicts/detect", json={"max_lessons": 0}).status_code == 422
    assert client.post(f"{API}/conflicts/detect", json={"start_after": "bad id"}).status_code == 422
    with_lesson = {"lesson_id": page["conflicts"][0]["lesson_id"], "start_after": "x"}
    assert client.post(f"{API}/conflicts/detect", json=with_lesson).status_code == 422


def test_scan_reports_are_truncated_to_the_configured_item_limit(memory_db: MemoryDatabase) -> None:
    services = MemoryServices.from_database(memory_db, scan_limits=ConflictScanLimits(max_report_items=1))
    client = make_client(services)
    for i in range(3):
        publish(client, f"idem_dup_{i}", title=f"Index orders.customer_id duplicate {i}")
    report = client.post(f"{API}/conflicts/detect", json={}).json()
    assert report["created_count"] == 3 and len(report["created"]) == 1 and report["truncated"]
    status = client.get(f"{API}/status").json()
    assert status["conflict_scan_limits"]["max_report_items"] == 1


def test_paginated_endpoints_keep_authentication_and_roles(client: TestClient) -> None:
    record = publish(client)
    anonymous = TestClient(client.app)
    for path in ("/trust?limit=1", f"/lessons/{record['lesson_id']}/versions?limit=1",
                 f"/lessons/{record['lesson_id']}/outcomes?limit=1", f"/audit/lessons/{record['lesson_id']}?limit=1",
                 "/conflicts?offset=1"):
        assert anonymous.get(f"{API}{path}").status_code == 401, path
    assert client.get(f"{API}/audit/lessons/{record['lesson_id']}", params={"limit": 1}, headers=AS_ALPHA).status_code == 403
    assert client.post(f"{API}/conflicts/detect", json={"max_lessons": 1}, headers=AS_ALPHA).status_code == 403
    assert client.get(f"{API}/trust", params={"limit": 1}, headers=AS_ALPHA).status_code == 200


# ================================================================== Settings-driven policy
def test_verification_policy_comes_from_create_app_settings(services: MemoryServices) -> None:
    assert services.lifecycle.policy_version == "verification-policy-2026.1"  # injected with the default
    settings = dataclasses.replace(Settings.from_env({}), verification_policy_version=CUSTOM_POLICY)
    client = make_client(services, settings)
    assert client.get(f"{API}/status").json()["verification_policy_version"] == CUSTOM_POLICY
    assert client.get("/health").json()["verification_policy_version"] == CUSTOM_POLICY  # same as Member 1

    record = publish(client)
    stale = make_report(LessonRecord.model_validate(record), verification_id="ver_old_policy")
    rejected = client.post(f"{API}/verification-reports", json=stale.model_dump(mode="json"))
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "VERIFICATION_FAILED"
    current = make_report(LessonRecord.model_validate(record), verification_id="ver_new_policy", policy=CUSTOM_POLICY)
    accepted = client.post(f"{API}/verification-reports", json=current.model_dump(mode="json"))
    assert accepted.status_code == 200 and accepted.json()["verification_policy_version"] == CUSTOM_POLICY


def test_lazy_services_use_settings_over_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "lazy.sqlite3"))
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "disabled")
    monkeypatch.setenv("VERIFICATION_POLICY_VERSION", "policy-from-env")
    monkeypatch.setenv("MEMORY_CONFLICT_SCAN_MAX_LESSONS", "7")
    settings = dataclasses.replace(Settings.from_env({}), app_env="test", verification_policy_version=CUSTOM_POLICY)
    app = create_app(settings, configure_logs=False)
    with TestClient(app) as lazy:
        body = lazy.get(f"{API}/status").json()
    assert body["verification_policy_version"] == CUSTOM_POLICY
    assert app.state.memory_services.lifecycle.policy_version == CUSTOM_POLICY
    assert body["conflict_scan_limits"]["max_lessons"] == 7


def test_invalid_scan_limits_fail_closed_at_request_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "bad.sqlite3"))
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "disabled")
    monkeypatch.setenv("MEMORY_CONFLICT_SCAN_BATCH_SIZE", "0")
    app = create_app(dataclasses.replace(Settings.from_env({}), app_env="test"), configure_logs=False)
    response = TestClient(app, raise_server_exceptions=False).get(f"{API}/status")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "MEMORY_DEPENDENCY_UNAVAILABLE"


def test_security_production_check_uses_settings_app_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "prod.sqlite3"))
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "disabled")
    monkeypatch.delenv("APP_ENV", raising=False)
    app = create_app(Settings.from_env({}), configure_logs=False)
    # Production Settings need a real provider to build the app, so swap them in afterwards:
    # the memory security config is built lazily from app.state.settings on the first request.
    app.state.settings = dataclasses.replace(Settings.from_env({}), app_env="production")
    response = TestClient(app, raise_server_exceptions=False).get(f"{API}/status")
    assert response.status_code == 503  # auth cannot be disabled in production, even if APP_ENV is unset
