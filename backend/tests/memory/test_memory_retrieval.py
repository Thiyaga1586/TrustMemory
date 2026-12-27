"""Lesson retrieval: FTS5 indexing, BM25 ranking, scope/lifecycle filtering, starter packs."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from backend.app.agents.runtime import AgentRuntime
from backend.app.contracts.enums import (
    LessonLifecycleStatus,
    LifecycleRecommendation,
    ProviderMode,
    ScopeMatchLevel,
)
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.retrieval import RetrievalQuery, RetrievalResponse, StarterPack, task_context_hash
from backend.app.contracts.tasks import TaskContext
from backend.app.domain.scope import check_lesson_scope
from backend.app.memory.db import MemoryDatabase, MemoryValidationError, transaction
from backend.app.memory.enums import MemoryTier
from backend.app.memory.lifecycle import LifecycleService
from backend.app.memory.repositories import LessonRepository
from backend.app.memory.retrieval import (
    COLUMN_WEIGHTS,
    SearchIndex,
    bm25_scores,
    check_search_index,
    match_expression,
    query_terms,
    rebuild_search_index,
    search_index_status,
    RetrievalService,
    task_query_text,
)
from backend.tests.memory.memory_seed import load_fixture, make_report

S = LessonLifecycleStatus
R = LifecycleRecommendation


# ----------------------------------------------------------------- helpers
@pytest.fixture
def lifecycle(memory_db: MemoryDatabase, clock, lesson_repo: LessonRepository) -> LifecycleService:
    return LifecycleService(memory_db, clock=clock, lessons=lesson_repo)


@pytest.fixture
def retrieval(memory_db: MemoryDatabase, clock, lesson_repo: LessonRepository) -> RetrievalService:
    return RetrievalService(memory_db, clock=clock, lessons=lesson_repo)


@pytest.fixture
def query() -> RetrievalQuery:
    return RetrievalQuery.model_validate(load_fixture("retrieval_query"))


@pytest.fixture
def task(query: RetrievalQuery) -> TaskContext:
    return query.task_context


def variant(draft: LessonDraft, **changes: Any) -> LessonDraft:
    """Copy of ``draft`` with dotted-path overrides, e.g. ``**{"scope.workload_profile": "MIXED"}``."""
    data = copy.deepcopy(draft.model_dump(mode="json"))
    for path, value in changes.items():
        target = data
        *parents, leaf = path.split(".")
        for key in parents:
            target = target[key]
        target[leaf] = value
    return LessonDraft.model_validate(data)


def vacuum_draft(draft: LessonDraft) -> LessonDraft:
    """Same (compatible) scope, unrelated topic."""
    return variant(
        draft,
        title="Schedule autovacuum tuning for bloated tables",
        description="When dead tuples accumulate, tighten autovacuum thresholds so table bloat stays bounded "
        "and sequential scans do not degrade.",
        **{
            "scope.query_pattern": "VACUUM ANALYZE",
            "scope.required_conditions": ["dead tuple ratio above threshold"],
            "preconditions": ["autovacuum is enabled"],
            "expected_effects": ["dead tuple ratio decreases"],
            "action.column_ids": ["status"],
            "action.expected_effects": ["bloat decreases"],
            "claims": [
                {
                    **draft.claims[0].model_dump(mode="json"),
                    "statement": "Tightening autovacuum thresholds keeps the dead tuple ratio bounded on this fixture.",
                    "expected_observation": "dead tuple ratio stays under the configured threshold",
                }
            ],
        },
    )


class Memory:
    """Small façade over the repositories to set up lessons in a given status."""

    def __init__(self, lessons: LessonRepository, lifecycle: LifecycleService) -> None:
        self.lessons = lessons
        self.lifecycle = lifecycle
        self.n = 0

    def publish(
        self, draft: LessonDraft, status: S = S.VERIFIED, tier: MemoryTier = MemoryTier.SHARED
    ) -> LessonRecord:
        self.n += 1
        record = self.lessons.publish_candidate(draft, f"idem_{self.n:04d}", memory_tier=tier).record
        return self.set_status(record, status)

    def set_status(self, record: LessonRecord, status: S, *, live: bool = False) -> LessonRecord:
        if status is S.CANDIDATE:
            return record
        self.n += 1
        if status in (S.VERIFIED, S.CONDITIONAL):
            rec = R.VERIFIED if status is S.VERIFIED else R.CONDITIONAL
            report = make_report(record, verification_id=f"ver_{self.n:04d}", recommendation=rec, live=live)
            return self.lifecycle.apply_verification_report(report)
        return self.lifecycle.transition_status(record.lesson_id, record.version, status, reason="test setup")


@pytest.fixture
def memory(lesson_repo: LessonRepository, lifecycle: LifecycleService) -> Memory:
    return Memory(lesson_repo, lifecycle)


def ids(response: RetrievalResponse | StarterPack) -> list[str]:
    items = response.results if isinstance(response, RetrievalResponse) else response.lessons
    return [item.lesson.lesson_id for item in items]


def q(query: RetrievalQuery, **changes: Any) -> RetrievalQuery:
    return RetrievalQuery.model_validate({**query.model_dump(mode="json"), **changes})


# ------------------------------------------------------- query sanitising
def test_query_terms_are_lowercased_deduplicated_and_stopword_free() -> None:
    assert query_terms("The Slow slow LOOKUP on orders, filtered by customer_id!") == (
        "slow",
        "lookup",
        "orders",
        "filtered",
        "customer",
        "id",
    )
    assert query_terms("") == ()
    assert query_terms("a I ? ! -- **") == ()
    assert len(query_terms(" ".join(f"term{i}" for i in range(100)))) == 32


def test_match_expression_quotes_every_term() -> None:
    assert match_expression(("orders", "customer")) == '"orders" OR "customer"'
    assert match_expression(()) is None


@pytest.mark.parametrize(
    "text",
    [
        '"unbalanced',
        "orders AND",
        "NEAR(orders customer)",
        "title:orders",
        "orders*",
        "^orders",
        "(",
        "'; DROP TABLE lessons; --",
    ],
)
def test_fts_syntax_in_query_text_is_neutralised(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft, text: str
) -> None:
    memory.publish(lesson_draft)
    response = retrieval.retrieve_lessons(q(query, query_text=text))
    assert len(response.results) == 1  # no FTS syntax error, lesson still scope-compatible
    with retrieval._db.connection() as c:
        assert c.execute("SELECT count(*) FROM lessons").fetchone()[0] == 1


# ------------------------------------------------------- index sync
def test_publish_indexes_lesson_in_same_transaction(
    memory_db: MemoryDatabase, memory: Memory, lesson_draft: LessonDraft
) -> None:
    record = memory.publish(lesson_draft, S.CANDIDATE)
    with memory_db.connection() as c:
        rows = c.execute(
            "SELECT lesson_id, version, title, claims, guidance, tags FROM lesson_search"
        ).fetchall()
        assert search_index_status(c).in_sync
    assert len(rows) == 1
    row = rows[0]
    assert (row["lesson_id"], row["version"], row["title"]) == (record.lesson_id, 1, lesson_draft.title)
    assert "B-tree index on orders(customer_id)" in row["claims"]
    assert "no existing index covers orders(customer_id)" in row["guidance"]
    for tag in (
        "SLOW_QUERY",
        "POSTGRESQL",
        "READ_HEAVY",
        "LARGE",
        "create_index",
        "fixture_pg_orders_v1",
        "customer_id",
    ):
        assert tag in row["tags"]


def test_new_versions_and_imports_are_indexed(
    memory_db: MemoryDatabase, memory: Memory, lesson_repo: LessonRepository, lesson_draft: LessonDraft
) -> None:
    record = memory.publish(lesson_draft, S.CANDIDATE)
    lesson_repo.create_version(
        record.lesson_id,
        variant(lesson_draft, title="Index orders.customer_id (revised)"),
        idempotency_key="v2",
        expected_current_version=1,
    )
    imported = LessonRecord.model_validate(
        {
            **load_fixture("lesson_record"),
            "lesson_id": "lesson_imported_ref",
            "version": 1,
            "lifecycle_status": "CANDIDATE",
            "verification_id": None,
            "verification_policy_version": None,
        }
    )
    lesson_repo.import_lesson_record(imported, memory_tier=MemoryTier.REFERENCE)
    with memory_db.connection() as c:
        indexed = {(r[0], r[1]) for r in c.execute("SELECT lesson_id, version FROM lesson_search")}
        status = search_index_status(c)
    assert indexed == {(record.lesson_id, 1), (record.lesson_id, 2), ("lesson_imported_ref", 1)}
    assert status.in_sync and status.indexed_rows == 3


def test_rolled_back_publish_leaves_no_index_rows(
    memory_db: MemoryDatabase, lesson_repo: LessonRepository, lesson_draft: LessonDraft
) -> None:
    with memory_db.connection() as c:
        with pytest.raises(RuntimeError):
            with transaction(c):
                lesson_repo.publish_candidate(lesson_draft, "idem_rollback", conn=c)
                assert c.execute("SELECT count(*) FROM lesson_search").fetchone()[0] == 1
                raise RuntimeError("abort")
        assert c.execute("SELECT count(*) FROM lesson_search").fetchone()[0] == 0


def test_update_and_delete_triggers_keep_index_in_sync(
    memory_db: MemoryDatabase, memory: Memory, lesson_draft: LessonDraft
) -> None:
    record = memory.publish(lesson_draft, S.CANDIDATE)
    with memory_db.connection() as c:
        c.execute(
            "UPDATE lesson_versions SET title = 'Renamed platypus lesson' WHERE lesson_id = ? AND version = 1",
            (record.lesson_id,),
        )
        assert c.execute("SELECT title FROM lesson_search").fetchone()[0] == "Renamed platypus lesson"
        assert (
            c.execute("SELECT count(*) FROM lesson_search WHERE lesson_search MATCH 'platypus'").fetchone()[0]
            == 1
        )
        with transaction(c):
            c.execute("PRAGMA defer_foreign_keys = ON")
            c.execute("DELETE FROM lessons WHERE lesson_id = ?", (record.lesson_id,))
        assert c.execute("SELECT count(*) FROM lesson_search").fetchone()[0] == 0
        assert search_index_status(c).in_sync


def test_status_changes_need_no_reindex(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    record = memory.publish(lesson_draft, S.VERIFIED)
    assert ids(retrieval.retrieve_lessons(query)) == [record.lesson_id]
    memory.set_status(record, S.QUARANTINED)
    response = retrieval.retrieve_lessons(query)
    assert response.results == []
    assert response.excluded_reasons == [f"{record.lesson_id} v1: lifecycle QUARANTINED is not eligible"]


def test_rebuild_and_integrity_check(
    memory_db: MemoryDatabase, memory: Memory, lesson_draft: LessonDraft
) -> None:
    memory.publish(lesson_draft, S.CANDIDATE)
    memory.publish(vacuum_draft(lesson_draft), S.CANDIDATE)
    index = SearchIndex(memory_db)
    index.check()
    with memory_db.connection() as c:
        c.execute("DELETE FROM lesson_search WHERE rowid = (SELECT min(rowid) FROM lesson_search)")
        drifted = search_index_status(c)
        assert (drifted.missing_rows, drifted.in_sync) == (1, False)
        restored = rebuild_search_index(c)
        check_search_index(c)
    assert restored.in_sync and restored.indexed_rows == 2
    assert index.status().in_sync


def test_migration_backfills_existing_versions(
    raw_db: MemoryDatabase, lesson_draft: LessonDraft, clock
) -> None:
    from backend.app.memory.db import MIGRATIONS, apply_migrations

    with raw_db.connection() as c:
        apply_migrations(c, MIGRATIONS[:1])  # schema without the search index
    raw_db_lessons = LessonRepository(raw_db, clock=clock)
    record = raw_db_lessons.publish_candidate(lesson_draft, "idem_before_fts").record
    raw_db.initialize()  # applies migration 2, which must backfill
    with raw_db.connection() as c:
        assert [(r[0], r[1]) for r in c.execute("SELECT lesson_id, version FROM lesson_search")] == [
            (record.lesson_id, 1)
        ]
        assert search_index_status(c).in_sync


# ------------------------------------------------------- search & ranking
def test_porter_stemming_matches_word_variants(
    memory_db: MemoryDatabase, memory: Memory, lesson_draft: LessonDraft
) -> None:
    memory.publish(lesson_draft, S.CANDIDATE)
    with memory_db.connection() as c:
        rowids = [r[0] for r in c.execute("SELECT rowid FROM lesson_versions")]
        assert bm25_scores(c, ("indexing", "lookups"), rowids)  # title: "Index ... lookup"
        assert bm25_scores(c, ("giraffe",), rowids) == {}


def test_relevant_lesson_outranks_unrelated_compatible_lesson(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    vacuum = memory.publish(vacuum_draft(lesson_draft))
    index = memory.publish(lesson_draft)
    response = retrieval.retrieve_lessons(query)
    assert ids(response) == [index.lesson_id, vacuum.lesson_id]
    assert [r.rank for r in response.results] == [1, 2]
    top, second = (r.relevance_components for r in response.results)
    assert top.semantic_similarity > second.semantic_similarity
    assert top.combined > second.combined
    assert top.semantic_similarity == pytest.approx(0.5 * 1.0 + 0.5 * 1.0, abs=0.2)


def test_title_matches_weigh_more_than_description_matches(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    assert COLUMN_WEIGHTS["title"] > COLUMN_WEIGHTS["description"]
    in_desc = memory.publish(
        variant(
            lesson_draft, title="Lesson alpha", description=lesson_draft.description + " Mentions okapi once."
        )
    )
    in_title = memory.publish(variant(lesson_draft, title="Lesson okapi"))
    response = retrieval.retrieve_lessons(q(query, query_text="okapi"))
    assert ids(response) == [in_title.lesson_id, in_desc.lesson_id]


def test_avoid_when_text_is_not_indexed(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    memory.publish(
        variant(lesson_draft, avoid_when=[*lesson_draft.avoid_when, "a flamingo replica lags behind"])
    )
    result = retrieval.retrieve_lessons(q(query, query_text="flamingo")).results[0]
    assert result.relevance_components.semantic_similarity == 0.0
    assert any("No query term matched" in item for item in result.limitations)


def test_compatible_lesson_without_term_match_is_ranked_last_with_limitation(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    unmatched = memory.publish(vacuum_draft(lesson_draft))
    matched = memory.publish(lesson_draft)
    response = retrieval.retrieve_lessons(q(query, query_text="customer_id lookup"))
    assert ids(response) == [matched.lesson_id, unmatched.lesson_id]
    last = response.results[1]
    assert last.relevance_components.semantic_similarity == 0.0
    assert last.relevance_components.combined == pytest.approx(0.5)
    assert any("No query term matched" in item for item in last.limitations)
    assert not any("No query term matched" in item for item in response.results[0].limitations)


def test_query_without_searchable_terms_falls_back_to_task_context(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    memory.publish(lesson_draft)
    result = retrieval.retrieve_lessons(q(query, query_text="?! --")).results[0]
    assert result.relevance_components.semantic_similarity > 0
    assert any("terms from the task context" in item for item in result.limitations)


def test_ranking_is_deterministic(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    for i in range(4):
        memory.publish(variant(lesson_draft, title=f"Index orders.customer_id variant {i}"))
    first = retrieval.retrieve_lessons(q(query, top_k=10))
    second = retrieval.retrieve_lessons(q(query, top_k=10))
    assert ids(first) == ids(second)
    assert [r.relevance_components for r in first.results] == [r.relevance_components for r in second.results]


# ------------------------------------------------------- scope filtering
@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"scope.workload_profile": "WRITE_HEAVY"}, "workload_profile WRITE_HEAVY is incompatible"),
        ({"scope.table_size_band": "SMALL"}, "table_size_band SMALL is incompatible"),
        ({"scope.maximum_database_version": "14.0"}, "above the lesson maximum 14.0"),
        ({"scope.minimum_database_version": "16.0"}, "below the lesson minimum 16.0"),
        ({"action.fixture_id": "fixture_pg_other_v1"}, "not the task fixture fixture_pg_orders_v1"),
        (
            {"scope.database_engine": "MYSQL", "action.database_engine": "MYSQL"},
            "database_engine MYSQL is incompatible",
        ),
    ],
)
def test_scope_incompatible_lessons_are_excluded_with_explanation(
    memory: Memory,
    retrieval: RetrievalService,
    query: RetrievalQuery,
    lesson_draft: LessonDraft,
    changes: dict[str, Any],
    expected: str,
) -> None:
    draft = variant(lesson_draft, **changes)
    assert check_lesson_scope(draft, query.task_context)[0] is False
    compatible = memory.publish(lesson_draft)
    incompatible = memory.publish(draft)
    response = retrieval.retrieve_lessons(query)
    assert ids(response) == [compatible.lesson_id]
    assert response.total_considered == 2
    assert response.excluded_count == 1
    assert len(response.excluded_reasons) == 1
    assert response.excluded_reasons[0].startswith(f"{incompatible.lesson_id} v1: ")
    assert expected in response.excluded_reasons[0]


def test_results_carry_compatible_scope_match_and_explanation(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    memory.publish(lesson_draft)
    result = retrieval.retrieve_lessons(query).results[0]
    assert result.lesson.scope_match is ScopeMatchLevel.COMPATIBLE
    assert result.relevance_components.scope_compatibility == 1.0
    assert result.scope_match_explanation == check_lesson_scope(lesson_draft, query.task_context)[1]


# ------------------------------------------------------- lifecycle filtering
@pytest.mark.parametrize("status", [S.CANDIDATE, S.NEEDS_REVIEW, S.QUARANTINED, S.DEPRECATED])
def test_ineligible_lifecycle_statuses_are_excluded_before_ranking(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft, status: S
) -> None:
    excluded = memory.publish(lesson_draft, status)
    # Even an otherwise incompatible lesson reports the lifecycle reason: lifecycle is checked first.
    memory.publish(variant(lesson_draft, **{"scope.workload_profile": "WRITE_HEAVY"}), status)
    for include_conditional in (False, True):
        response = retrieval.retrieve_lessons(q(query, include_conditional=include_conditional))
        assert response.results == []
        assert response.excluded_count == 2
        assert (
            f"{excluded.lesson_id} v1: lifecycle {status.value} is not eligible" in response.excluded_reasons
        )
        assert all("lifecycle" in reason for reason in response.excluded_reasons)


def test_conditional_lessons_require_include_conditional(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    conditional = memory.publish(lesson_draft, S.CONDITIONAL)
    assert conditional.lifecycle_status is S.CONDITIONAL
    default = retrieval.retrieve_lessons(query)
    assert default.results == []
    assert default.excluded_reasons == [
        f"{conditional.lesson_id} v1: lifecycle CONDITIONAL is not eligible (include_conditional is false)"
    ]
    included = retrieval.retrieve_lessons(q(query, include_conditional=True))
    result = included.results[0]
    assert result.lesson.lifecycle_status is S.CONDITIONAL
    assert result.relevance_components.lifecycle_factor == 0.6
    assert result.verification_reference == conditional.verification_id
    assert any(item.startswith("CONDITIONAL lesson") for item in result.limitations)
    assert included.excluded_count == 0


def test_verified_outranks_equally_relevant_conditional(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    conditional = memory.publish(lesson_draft, S.CONDITIONAL)
    verified = memory.publish(variant(lesson_draft, description=lesson_draft.description + " Copy."))
    response = retrieval.retrieve_lessons(q(query, include_conditional=True))
    assert ids(response) == [verified.lesson_id, conditional.lesson_id]


def test_newest_eligible_version_is_used_and_newer_ineligible_version_noted(
    memory: Memory,
    lesson_repo: LessonRepository,
    retrieval: RetrievalService,
    query: RetrievalQuery,
    lesson_draft: LessonDraft,
) -> None:
    v1 = memory.publish(lesson_draft)
    v2 = lesson_repo.create_version(
        v1.lesson_id,
        variant(lesson_draft, title="Index orders.customer_id, revised"),
        idempotency_key="v2",
        expected_current_version=1,
    ).record
    result = retrieval.retrieve_lessons(query).results[0]
    assert (result.lesson.version, result.lesson.title) == (1, lesson_draft.title)
    assert "Newer version 2 is CANDIDATE and was not used; this result is version 1." in result.limitations
    memory.set_status(v2, S.VERIFIED)
    result = retrieval.retrieve_lessons(query).results[0]
    assert (result.lesson.version, result.lesson.title) == (2, "Index orders.customer_id, revised")
    assert not any(item.startswith("Newer version") for item in result.limitations)


# ------------------------------------------------------- response details
def test_top_k_limits_results_but_not_counts(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    for i in range(5):
        memory.publish(variant(lesson_draft, title=f"Index orders.customer_id option {i}"))
    memory.publish(vacuum_draft(lesson_draft), S.CANDIDATE)
    response = retrieval.retrieve_lessons(q(query, top_k=2))
    assert [r.rank for r in response.results] == [1, 2]
    assert response.total_considered == 6
    assert response.excluded_count == 1
    assert len(retrieval.retrieve_lessons(q(query, top_k=10)).results) == 5


def test_empty_memory_returns_valid_empty_response(
    retrieval: RetrievalService, query: RetrievalQuery
) -> None:
    response = retrieval.retrieve_lessons(query)
    assert response.results == []
    assert (response.total_considered, response.excluded_count, response.excluded_reasons) == (0, 0, [])
    assert response.request_id == query.request_id
    assert response.memory_mode is ProviderMode.LIVE and response.is_simulated is False
    assert response.memory_snapshot_version.startswith("sqlite-memory:schema")
    RetrievalResponse.model_validate_json(response.model_dump_json())


def test_excluded_reasons_are_capped_at_ten(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    for i in range(12):
        memory.publish(variant(lesson_draft, title=f"Candidate {i}"), S.CANDIDATE)
    response = retrieval.retrieve_lessons(query)
    assert response.excluded_count == 12
    assert len(response.excluded_reasons) == 10


def test_verification_reference_and_simulation_limitations(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    simulated = memory.publish(lesson_draft)
    live_candidate = memory.publish(variant(lesson_draft, title="Index orders.customer_id live"), S.CANDIDATE)
    live = memory.set_status(live_candidate, S.VERIFIED, live=True)
    results = {r.lesson.lesson_id: r for r in retrieval.retrieve_lessons(q(query, top_k=5)).results}
    sim, real = results[simulated.lesson_id], results[live.lesson_id]
    assert sim.verification_reference == sim.lesson.verification_id == simulated.verification_id
    assert real.verification_reference == live.verification_id
    assert any("simulated (FAKE) verifier" in item for item in sim.limitations)
    assert not any("simulated (FAKE) verifier" in item for item in real.limitations)
    assert any(item.startswith("Verifier limitation:") for item in sim.limitations)
    for result in results.values():
        assert len(result.limitations) <= 10 and all(len(item) <= 240 for item in result.limitations)


def test_reference_tier_lessons_are_retrievable_and_labelled(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    memory.publish(lesson_draft, tier=MemoryTier.REFERENCE)
    result = retrieval.retrieve_lessons(query).results[0]
    assert any(item.startswith("Reference-tier lesson") for item in result.limitations)


def test_retrieve_rejects_non_contract_input(retrieval: RetrievalService) -> None:
    with pytest.raises(MemoryValidationError):
        retrieval.retrieve_lessons({"request_id": "x"})  # type: ignore[arg-type]


def test_retrieval_does_not_write(
    memory_db: MemoryDatabase,
    memory: Memory,
    retrieval: RetrievalService,
    query: RetrievalQuery,
    lesson_draft: LessonDraft,
) -> None:
    memory.publish(lesson_draft)
    with memory_db.connection() as c:
        before = c.execute("SELECT count(*) FROM audit_events").fetchone()[0]
    retrieval.retrieve_lessons(query)
    retrieval.build_starter_pack("agent_beta", query.task_context)
    with memory_db.connection() as c:
        assert c.execute("SELECT count(*) FROM audit_events").fetchone()[0] == before


def test_retrieval_can_join_caller_connection(
    memory_db: MemoryDatabase,
    memory: Memory,
    retrieval: RetrievalService,
    query: RetrievalQuery,
    lesson_draft: LessonDraft,
) -> None:
    record = memory.publish(lesson_draft)
    with memory_db.connection() as c:
        with transaction(c, mode="DEFERRED"):
            assert ids(retrieval.retrieve_lessons(query, conn=c)) == [record.lesson_id]


# ------------------------------------------------------- starter packs
def test_starter_pack_matches_member1_acceptance_checks(
    memory: Memory, retrieval: RetrievalService, task: TaskContext, lesson_draft: LessonDraft
) -> None:
    good = memory.publish(lesson_draft)
    memory.publish(variant(lesson_draft, **{"scope.workload_profile": "WRITE_HEAVY"}))
    memory.publish(vacuum_draft(lesson_draft), S.CANDIDATE)
    pack = retrieval.build_starter_pack("agent_beta", task)
    StarterPack.model_validate_json(pack.model_dump_json())
    # ModeService.solve_and_verify rejects packs failing these two checks.
    assert pack.agent_id == "agent_beta"
    assert pack.task_context_hash == task_context_hash(task)
    assert pack.memory_mode is ProviderMode.LIVE and pack.is_simulated is False
    assert pack.pack_id.startswith("starter_pack_agent_beta_")
    # AgentRuntime only applies COMPATIBLE VERIFIED/CONDITIONAL lessons.
    assert [r.lesson.lesson_id for r in AgentRuntime._compatible_candidates(pack)] == [good.lesson_id]
    reasons = {item.reason for item in pack.excluded_lessons}
    assert "lifecycle CANDIDATE is not eligible" in reasons
    assert any("workload_profile WRITE_HEAVY is incompatible" in reason for reason in reasons)
    assert any("SQLite FTS5/BM25" in note for note in pack.onboarding_notes)


def test_starter_pack_respects_top_k_and_lists_lower_ranked_lessons(
    memory: Memory, retrieval: RetrievalService, task: TaskContext, lesson_draft: LessonDraft
) -> None:
    for i in range(5):
        memory.publish(variant(lesson_draft, title=f"Index orders.customer_id option {i}"))
    pack = retrieval.build_starter_pack("agent_beta", task)
    assert len(pack.lessons) == 3
    below = [item for item in pack.excluded_lessons if "ranked below the top 3" in item.reason]
    assert len(below) == 2
    assert {item.lesson_id for item in below}.isdisjoint(ids(pack))
    assert len(retrieval.build_starter_pack("agent_gamma", task, top_k=1).lessons) == 1


def test_starter_pack_excludes_conditional_by_default(
    memory: Memory, retrieval: RetrievalService, task: TaskContext, lesson_draft: LessonDraft
) -> None:
    memory.publish(lesson_draft, S.CONDITIONAL)
    assert retrieval.build_starter_pack("agent_beta", task).lessons == []
    pack = retrieval.build_starter_pack("agent_beta", task, include_conditional=True)
    assert [r.lesson.lifecycle_status for r in pack.lessons] == [S.CONDITIONAL]
    assert any("VERIFIED or CONDITIONAL" in note for note in pack.onboarding_notes)


def test_empty_starter_pack_is_valid_and_explains_itself(
    retrieval: RetrievalService, task: TaskContext
) -> None:
    pack = retrieval.build_starter_pack("agent_beta", task)
    assert pack.lessons == [] and pack.excluded_lessons == []
    assert any("No compatible verified lesson" in note for note in pack.onboarding_notes)
    assert pack.task_context_hash == task_context_hash(task)


def test_starter_pack_id_is_stable_until_memory_changes(
    memory: Memory, retrieval: RetrievalService, task: TaskContext, lesson_draft: LessonDraft
) -> None:
    memory.publish(lesson_draft)
    first = retrieval.build_starter_pack("agent_beta", task)
    assert retrieval.build_starter_pack("agent_beta", task).pack_id == first.pack_id
    memory.publish(vacuum_draft(lesson_draft))
    changed = retrieval.build_starter_pack("agent_beta", task)
    assert changed.pack_id != first.pack_id
    assert changed.memory_snapshot_version != first.memory_snapshot_version


def test_starter_pack_query_uses_task_context(task: TaskContext) -> None:
    text = task_query_text(task)
    for part in ("SLOW_QUERY", "POSTGRESQL", "READ_HEAVY", "query_template_orders_lookup", "orders"):
        assert part in text
    assert len(text) <= 2000


def test_starter_pack_excluded_lessons_are_capped(
    memory: Memory, retrieval: RetrievalService, task: TaskContext, lesson_draft: LessonDraft
) -> None:
    for i in range(22):
        memory.publish(variant(lesson_draft, title=f"Candidate {i}"), S.CANDIDATE)
    pack = retrieval.build_starter_pack("agent_beta", task)
    assert len(pack.excluded_lessons) == 20


@pytest.mark.parametrize("agent_id", ["", "bad agent id", "x" * 129])
def test_starter_pack_rejects_invalid_agent_id(
    retrieval: RetrievalService, task: TaskContext, agent_id: str
) -> None:
    with pytest.raises(MemoryValidationError):
        retrieval.build_starter_pack(agent_id, task)


def test_starter_pack_rejects_non_task(retrieval: RetrievalService) -> None:
    with pytest.raises(MemoryValidationError):
        retrieval.build_starter_pack("agent_beta", {"task_id": "x"})  # type: ignore[arg-type]


# ------------------------------------------------------- trust & freshness limitations
from datetime import datetime, timedelta, timezone  # noqa: E402

from backend.app.memory.retrieval import trust_limitations  # noqa: E402
from backend.app.memory.trust import TrustPolicy, TrustService  # noqa: E402

REPORT_TIME = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)  # fixture verification created_at (approx.)


def _service(
    memory_db: MemoryDatabase,
    lesson_repo: LessonRepository,
    *,
    days_later: float | None = None,
    policy: TrustPolicy | None = None,
) -> RetrievalService:
    clock = None if days_later is None else (lambda: REPORT_TIME + timedelta(days=days_later))
    trust = TrustService(memory_db, policy=policy, lessons=lesson_repo)
    kwargs: dict[str, Any] = {"lessons": lesson_repo, "trust": trust}
    if clock is not None:
        kwargs["clock"] = clock
    return RetrievalService(memory_db, **kwargs)


def _warnings(limitations: list[str]) -> list[str]:
    return [item for item in limitations if item.startswith("WARNING:")]


def test_every_result_carries_a_trust_and_freshness_summary_first(
    memory: Memory, retrieval: RetrievalService, query: RetrievalQuery, lesson_draft: LessonDraft
) -> None:
    memory.publish(lesson_draft)
    result = retrieval.retrieve_lessons(query).results[0]
    summary = result.limitations[0]
    assert summary.startswith(
        "Trust MEDIUM (effective score "
    )  # simulated (FAKE) verification caps at MEDIUM
    assert "trust-policy-2026.1" in summary
    assert "freshness FRESH (0 days since newest verification evidence)" in summary
    assert _warnings(result.limitations) == []


def test_low_trust_is_warned(
    memory_db: MemoryDatabase,
    memory: Memory,
    lesson_repo: LessonRepository,
    query: RetrievalQuery,
    lesson_draft: LessonDraft,
) -> None:
    memory.publish(lesson_draft)
    strict = TrustPolicy(high_threshold=0.95, medium_threshold=0.9, low_threshold=0.25)
    result = _service(memory_db, lesson_repo, policy=strict).retrieve_lessons(query).results[0]
    warning = result.limitations[0]
    assert warning.startswith("WARNING: LOW trust (effective score ")
    assert "simulated (FAKE)" in warning  # first reason is explained
    assert warning.endswith("Do not apply without independent checks.")
    assert result.limitations[1].startswith("Trust LOW")


def test_untrusted_is_warned(
    memory_db: MemoryDatabase,
    memory: Memory,
    lesson_repo: LessonRepository,
    query: RetrievalQuery,
    lesson_draft: LessonDraft,
) -> None:
    memory.publish(lesson_draft)
    harsh = TrustPolicy(high_threshold=0.99, medium_threshold=0.98, low_threshold=0.97)
    result = _service(memory_db, lesson_repo, policy=harsh).retrieve_lessons(query).results[0]
    assert result.limitations[0].startswith("WARNING: UNTRUSTED trust")
    assert result.limitations[1].startswith("Trust UNTRUSTED")


def test_medium_and_high_trust_are_not_warned(
    memory_db: MemoryDatabase,
    memory: Memory,
    lesson_repo: LessonRepository,
    query: RetrievalQuery,
    lesson_draft: LessonDraft,
) -> None:
    candidate = memory.publish(lesson_draft, S.CANDIDATE)
    memory.set_status(candidate, S.VERIFIED, live=True)
    result = _service(memory_db, lesson_repo).retrieve_lessons(query).results[0]
    assert result.limitations[0].startswith("Trust HIGH")
    assert _warnings(result.limitations) == []


@pytest.mark.parametrize(
    ("days", "level", "phrase"),
    [
        (100, "AGING", "confirm it still holds."),
        (200, "STALE", "re-verify before relying on this lesson."),
    ],
)
def test_aging_and_stale_evidence_is_warned(
    memory_db: MemoryDatabase,
    memory: Memory,
    lesson_repo: LessonRepository,
    query: RetrievalQuery,
    lesson_draft: LessonDraft,
    days: int,
    level: str,
    phrase: str,
) -> None:
    # Live verification keeps trust >= MEDIUM, so only the freshness warning appears.
    memory.set_status(memory.publish(lesson_draft, S.CANDIDATE), S.VERIFIED, live=True)
    result = _service(memory_db, lesson_repo, days_later=days).retrieve_lessons(query).results[0]
    warnings = _warnings(result.limitations)
    assert len(warnings) == 1
    assert warnings[0].startswith(
        f"WARNING: {level} evidence - newest verification evidence is {days} days old"
    )
    assert warnings[0].endswith(phrase)
    assert f"freshness {level} ({days} days" in result.limitations[1]


def test_low_trust_and_stale_warnings_both_appear_before_summary(
    memory_db: MemoryDatabase,
    memory: Memory,
    lesson_repo: LessonRepository,
    query: RetrievalQuery,
    lesson_draft: LessonDraft,
) -> None:
    memory.publish(lesson_draft)
    strict = TrustPolicy(high_threshold=0.95, medium_threshold=0.9, low_threshold=0.25)
    result = (
        _service(memory_db, lesson_repo, days_later=365, policy=strict).retrieve_lessons(query).results[0]
    )
    assert result.limitations[0].startswith("WARNING: LOW trust")
    assert result.limitations[1].startswith("WARNING: STALE evidence")
    assert result.limitations[2].startswith("Trust LOW")


def test_trust_warnings_survive_limitation_cap(
    memory_db: MemoryDatabase,
    memory: Memory,
    lesson_repo: LessonRepository,
    query: RetrievalQuery,
    lesson_draft: LessonDraft,
) -> None:
    v1 = memory.set_status(memory.publish(lesson_draft, S.CANDIDATE), S.VERIFIED, live=True)
    for version in range(2, 14):  # 12 newer CANDIDATE versions -> 12 "Newer version" notes
        lesson_repo.create_version(
            v1.lesson_id,
            variant(lesson_draft, title=f"Index orders.customer_id revision {version}"),
            idempotency_key=f"rev_{version}",
            expected_current_version=version - 1,
        )
    result = _service(memory_db, lesson_repo, days_later=200).retrieve_lessons(query).results[0]
    assert result.lesson.version == 1
    assert len(result.limitations) == 10
    assert all(len(item) <= 240 for item in result.limitations)
    assert result.limitations[0].startswith("WARNING: STALE evidence")
    assert result.limitations[1].startswith("Trust MEDIUM")


def test_trust_does_not_change_ranking_eligibility_or_starter_packs(
    memory_db: MemoryDatabase,
    memory: Memory,
    lesson_repo: LessonRepository,
    retrieval: RetrievalService,
    query: RetrievalQuery,
    task: TaskContext,
    lesson_draft: LessonDraft,
) -> None:
    memory.publish(vacuum_draft(lesson_draft))
    memory.publish(lesson_draft)
    memory.publish(variant(lesson_draft, title="Index orders.customer_id conditional"), S.CONDITIONAL)
    memory.publish(variant(lesson_draft, **{"scope.workload_profile": "WRITE_HEAVY"}))
    memory.publish(variant(lesson_draft, title="Candidate only"), S.CANDIDATE)
    harsh = _service(
        memory_db,
        lesson_repo,
        days_later=400,
        policy=TrustPolicy(high_threshold=0.99, medium_threshold=0.98, low_threshold=0.97),
    )
    for include_conditional in (False, True):
        normal = retrieval.retrieve_lessons(q(query, top_k=10, include_conditional=include_conditional))
        warned = harsh.retrieve_lessons(q(query, top_k=10, include_conditional=include_conditional))
        assert ids(warned) == ids(normal)
        assert [r.relevance_components for r in warned.results] == [
            r.relevance_components for r in normal.results
        ]
        assert [r.lesson for r in warned.results] == [r.lesson for r in normal.results]
        assert (warned.total_considered, warned.excluded_count, warned.excluded_reasons) == (
            normal.total_considered,
            normal.excluded_count,
            normal.excluded_reasons,
        )
        assert all(_warnings(r.limitations) for r in warned.results)
    normal_pack = retrieval.build_starter_pack("agent_beta", task)
    warned_pack = harsh.build_starter_pack("agent_beta", task)
    assert ids(warned_pack) == ids(normal_pack)
    assert warned_pack.excluded_lessons == normal_pack.excluded_lessons
    assert warned_pack.task_context_hash == normal_pack.task_context_hash == task_context_hash(task)
    assert [r.lesson.lesson_id for r in AgentRuntime._compatible_candidates(warned_pack)] == ids(warned_pack)
    StarterPack.model_validate_json(warned_pack.model_dump_json())


def test_trust_aware_retrieval_is_read_only(
    memory_db: MemoryDatabase,
    memory: Memory,
    outcome_feedback,
    retrieval: RetrievalService,
    query: RetrievalQuery,
    task: TaskContext,
    lesson_draft: LessonDraft,
) -> None:
    from backend.app.memory.lifecycle import OutcomeRepository

    record = memory.publish(lesson_draft)
    OutcomeRepository(memory_db).record_outcome(
        outcome_feedback.model_copy(update={"lesson_id": record.lesson_id, "lesson_version": record.version})
    )
    tables = (
        "lessons",
        "lesson_versions",
        "verification_references",
        "outcomes",
        "audit_events",
        "lesson_search",
    )
    with memory_db.connection() as c:
        before = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}
        changes = c.total_changes
        with transaction(c, mode="DEFERRED"):
            result = retrieval.retrieve_lessons(query, conn=c).results[0]
            retrieval.build_starter_pack("agent_beta", task, conn=c)
        assert c.total_changes == changes
        assert {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables} == before
    assert result.limitations[0].startswith("Trust ")


def test_trust_limitations_helper_handles_missing_assessment() -> None:
    assert trust_limitations(None) == []


def test_live_retrieval_strict_current_version_expiry_and_feedback(
    memory_db, memory, lesson_repo, query, lesson_draft, clock, outcome_feedback
):
    from datetime import timedelta
    from backend.app.memory.lifecycle.outcomes import OutcomeRepository
    from backend.app.contracts.enums import OutcomeType

    record = memory.set_status(memory.publish(lesson_draft, S.CANDIDATE), S.VERIFIED, live=True)
    service = RetrievalService(memory_db, clock=clock, strict_eligibility=True)
    assert ids(service.retrieve_lessons(query)) == [record.lesson_id]
    expired = RetrievalService(
        memory_db, clock=lambda: clock() + timedelta(days=100), strict_eligibility=True
    )
    assert not expired.retrieve_lessons(query).results
    feedback = outcome_feedback.model_copy(
        update={
            "lesson_id": record.lesson_id,
            "lesson_version": record.version,
            "outcome": OutcomeType.FAILURE,
            "scope": record.draft.scope,
        }
    )
    OutcomeRepository(
        memory_db, clock=lambda: clock() + timedelta(seconds=1), review_on_failure=True
    ).record_outcome(feedback)
    assert lesson_repo.get_lesson(record.lesson_id).lifecycle_status is S.NEEDS_REVIEW
    assert not service.retrieve_lessons(query).results
    lesson_repo.create_version(
        record.lesson_id,
        variant(lesson_draft, title="Revised lesson"),
        idempotency_key="new_version",
        expected_current_version=record.version,
    )
    assert not service.retrieve_lessons(query).results


def test_hybrid_embeddings_cache_and_fallback(memory_db, memory, query, lesson_draft, clock):
    from pathlib import Path
    from backend.app.memory.retrieval.embeddings import DomainEmbeddingProvider

    memory.publish(lesson_draft)
    service = RetrievalService(memory_db, clock=clock, embedding_provider=DomainEmbeddingProvider())
    result = service.retrieve_lessons(q(query, query_text="accelerate customer search")).results[0]
    assert any("Hybrid trustmemory-domain-concepts" in note for note in result.limitations)
    assert Path(memory_db.path + ".embeddings.sqlite3").exists()

    class Unavailable:
        model_id = "unavailable"

        def embed(self, texts):
            raise RuntimeError("model missing")

    fallback = RetrievalService(memory_db, clock=clock, embedding_provider=Unavailable())
    assert any("lexical fallback" in note for note in fallback.retrieve_lessons(query).results[0].limitations)


def test_labelled_retrieval_policy_comparison(memory_db, memory, query, lesson_draft, clock, capsys):
    from backend.app.memory.retrieval.embeddings import DomainEmbeddingProvider

    index = memory.publish(lesson_draft)
    stats = memory.publish(vacuum_draft(lesson_draft))
    memory.publish(
        variant(lesson_draft, title="Accelerate customer search", **{"scope.workload_profile": "WRITE_HEAVY"})
    )
    # Labels chosen from the two lesson descriptions, not any measured ranking.
    holdout = [
        ("accelerate selective lookup", index.lesson_id),
        ("customer search performance", index.lesson_id),
        ("dead tuple ratio", stats.lesson_id),
        ("autovacuum tuning", stats.lesson_id),
    ]
    scores = {}
    for mode in ("lexical", "semantic", "hybrid"):
        service = RetrievalService(
            memory_db, clock=clock, embedding_provider=DomainEmbeddingProvider(), ranking_mode=mode
        )
        hits = 0
        for text, expected in holdout:
            result = service.retrieve_lessons(q(query, query_text=text, top_k=1))
            hits += result.results[0].lesson.lesson_id == expected
            assert result.excluded_count == 1
        scores[mode] = hits
    print("Holdout Hit@1:", scores)
    assert scores["hybrid"] >= 3
