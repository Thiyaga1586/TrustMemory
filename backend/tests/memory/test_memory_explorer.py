"""Knowledge Explorer endpoint: browse and FTS5/BM25 search over current lesson versions."""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from backend.app.memory.api import MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryValidationError
from backend.app.memory.retrieval.explorer import LessonExplorer
from backend.tests.memory.memory_seed import load_fixture
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.tests.memory.test_memory_api import AS_ALPHA, API, OPERATOR_TOKEN, draft, publish, test_security, verify

EXPLORE = f"{API}/explorer/lessons"


@pytest.fixture
def services(memory_db: MemoryDatabase) -> MemoryServices:
    return MemoryServices.from_database(memory_db)


@pytest.fixture
def client(services: MemoryServices) -> TestClient:
    app = create_app(Settings.from_env({}), configure_logs=False)
    app.state.memory_services = services
    app.state.memory_security = test_security()
    return TestClient(app, headers={"Authorization": f"Bearer {OPERATOR_TOKEN}"})


def _claims(statement: str) -> list[dict]:
    claims = copy.deepcopy(load_fixture("lesson_draft")["claims"])
    claims[0]["statement"] = statement
    return claims


def seed(client: TestClient) -> dict[str, dict]:
    lessons = {
        "index": publish(client, "idem_x1", title="Composite index fixes slow orders lookup"),
        "vacuum": publish(
            client,
            "idem_x2",
            title="Vacuum reclaims bloated heap pages",
            claims=_claims("Running vacuum on the bloated orders heap reduces the table size on disk noticeably."),
        ),
        "stats": publish(client, "idem_x3", title="Analyze refreshes stale planner statistics"),
    }
    verify(client, lessons["stats"], vid="ver_explorer_1")
    return lessons


def test_browse_lists_current_lessons_of_every_status_with_paging(client: TestClient) -> None:
    lessons = seed(client)
    body = client.get(EXPLORE).json()
    assert body["query"] is None and body["count"] == 3 and not body["has_more"] and body["limit"] == 25
    statuses = {hit["record"]["lesson_id"]: hit["record"]["lifecycle_status"] for hit in body["lessons"]}
    assert statuses[lessons["stats"]["lesson_id"]] == "VERIFIED"
    assert statuses[lessons["index"]["lesson_id"]] == "CANDIDATE"  # unverified lessons are shown, labelled
    assert all(hit["score"] is None and hit["memory_tier"] == "SHARED" for hit in body["lessons"])
    assert body["lessons"][0]["record"]["lesson_id"] == lessons["stats"]["lesson_id"]  # most recently updated

    first = client.get(EXPLORE, params={"limit": 2}).json()
    assert first["count"] == 2 and first["has_more"] and first["next_offset"] == 2
    rest = client.get(EXPLORE, params={"limit": 2, "offset": 2}).json()
    assert rest["count"] == 1 and not rest["has_more"] and rest["next_offset"] is None
    ids = [h["record"]["lesson_id"] for h in first["lessons"] + rest["lessons"]]
    assert sorted(ids) == sorted(lesson["lesson_id"] for lesson in lessons.values())

    verified = client.get(EXPLORE, params={"lifecycle_status": "VERIFIED"}).json()
    assert [h["record"]["lesson_id"] for h in verified["lessons"]] == [lessons["stats"]["lesson_id"]]
    assert client.get(EXPLORE, params={"memory_tier": "REFERENCE"}).json()["count"] == 0


def test_search_ranks_by_bm25_and_respects_filters(client: TestClient) -> None:
    lessons = seed(client)
    body = client.get(EXPLORE, params={"q": "vacuum bloated heap"}).json()
    assert body["query"] == "vacuum bloated heap"
    assert body["lessons"][0]["record"]["lesson_id"] == lessons["vacuum"]["lesson_id"]
    assert body["lessons"][0]["score"] > 0
    scores = [hit["score"] for hit in body["lessons"]]
    assert scores == sorted(scores, reverse=True)

    planner = client.get(EXPLORE, params={"q": "planner statistics", "lifecycle_status": "VERIFIED"}).json()
    assert [h["record"]["lesson_id"] for h in planner["lessons"]] == [lessons["stats"]["lesson_id"]]
    assert client.get(EXPLORE, params={"q": "planner statistics", "lifecycle_status": "QUARANTINED"}).json()["count"] == 0
    assert client.get(EXPLORE, params={"q": "zebra unicorn"}).json()["count"] == 0
    assert client.get(EXPLORE, params={"q": "the and of"}).json()["count"] == 0  # stop words only
    assert client.get(EXPLORE, params={"q": "   "}).json()["query"] is None  # blank = browse

    paged = client.get(EXPLORE, params={"q": "orders", "limit": 1}).json()
    assert paged["count"] == 1 and paged["has_more"]


def test_search_only_matches_current_versions(client: TestClient) -> None:
    record = publish(client, "idem_cur", title="Partition pruning speeds archival scans")
    revised = client.post(
        f"{API}/lessons/{record['lesson_id']}/versions",
        json={
            "draft": draft(title="Covering index speeds archival scans"),
            "idempotency_key": "idem_cur_v2",
            "expected_current_version": 1,
        },
    )
    assert revised.status_code == 201
    assert client.get(EXPLORE, params={"q": "partition pruning"}).json()["count"] == 0
    hits = client.get(EXPLORE, params={"q": "covering archival"}).json()["lessons"]
    assert [(h["record"]["lesson_id"], h["record"]["version"]) for h in hits] == [(record["lesson_id"], 2)]


@pytest.mark.parametrize("text", ['" OR *', "NEAR(a b)", "title:orders", "a AND NOT b", "^orders*", "'; DROP TABLE lessons;--"])
def test_fts_syntax_in_search_text_is_treated_as_plain_words(client: TestClient, text: str) -> None:
    seed(client)
    response = client.get(EXPLORE, params={"q": text})
    assert response.status_code == 200, response.text


def test_explorer_validation_and_auth(client: TestClient) -> None:
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}, {"q": "x" * 501}, {"lifecycle_status": "BOGUS"},
                   {"memory_tier": "NOPE"}):
        assert client.get(EXPLORE, params=params).status_code == 422, params
    assert client.get(EXPLORE, params={"memory_tier": "PRIVATE"}).status_code == 422  # episodes are never browsable
    assert TestClient(client.app).get(EXPLORE).status_code == 401
    assert client.get(EXPLORE, headers=AS_ALPHA).status_code == 200  # any principal may read shared memory


def test_explorer_service_validates_directly(memory_db: MemoryDatabase) -> None:
    explorer = LessonExplorer(memory_db)
    with pytest.raises(MemoryValidationError):
        explorer.search("x" * 501)
    with pytest.raises(MemoryValidationError):
        explorer.browse(limit=101)
    assert explorer.search("").items == []
