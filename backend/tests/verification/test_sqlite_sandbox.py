import concurrent.futures
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import TypeAdapter, ValidationError

from backend.app.contracts.actions import (
    ActionSpec,
    AnalyzeTableAction,
    CacheReadQueryAction,
    CreateIndexAction,
    RetryWithBackoffAction,
)
from backend.app.contracts.enums import DatabaseEngine, ToolExecutionStatus
from backend.app.contracts.tasks import TaskContext
from backend.app.verification.cache import ReadCache
from backend.app.verification.fixtures import QUERY_ID, get_fixture
from backend.app.verification.sandbox import Sandbox


def action(cls, name, **kwargs):
    return cls(fixture_id=f"fixture_sqlite_{name}_v1", database_engine=DatabaseEngine.SQLITE, **kwargs)


def index(name="orders", columns=None):
    return action(
        CreateIndexAction,
        name,
        table_id="orders",
        column_ids=columns or ["customer_id"],
        expected_effects=["lookup improvement"],
    )


def retry(name="lock", **kwargs):
    return action(
        RetryWithBackoffAction,
        name,
        max_attempts=kwargs.pop("max_attempts", 3),
        initial_delay_ms=kwargs.pop("initial_delay_ms", 10),
        maximum_delay_ms=kwargs.pop("maximum_delay_ms", 40),
        deadline_ms=kwargs.pop("deadline_ms", 100),
        **kwargs,
    )


def task_for(act):
    f = get_fixture(act.fixture_id)
    return TaskContext(
        task_id="task_1",
        description="Test controlled SQLite query",
        fault_type=f.fault,
        database_engine=DatabaseEngine.SQLITE,
        database_version=sqlite3.sqlite_version,
        workload_profile=f.workload,
        fixture_id=f.fixture_id,
        query_template_id=QUERY_ID,
        table_ids=["orders"],
        row_count_band=f.row_count_band,
    )


@pytest.mark.parametrize("name", ["orders", "orders_holdout"])
def test_index_improves_selective_read(name):
    r = Sandbox().experiment(index(name))
    assert r["metrics"]["correct"] == 1
    assert r["metrics"]["improved"] == 1
    assert r["metrics"]["plan_changed"] == 1
    assert "idx_candidate" in " ".join(r["candidate"]["plan"])
    assert r["fixture"]["checksum"] == get_fixture(index(name).fixture_id).checksum


@pytest.mark.parametrize("name", ["empty", "low_selectivity", "indexed", "write", "write_holdout"])
def test_index_regression_or_no_benefit_is_measured(name):
    r = Sandbox().experiment(index(name))
    assert r["metrics"]["correct"] == 1
    assert r["metrics"]["action_success"] == 1
    if name == "indexed":
        assert any("already present" in obs for obs in r["observations"])
    if name.startswith("write"):
        assert r["metrics"]["write_overhead_ratio"] > 0


def test_composite_and_wrong_column():
    r = Sandbox().experiment(index(columns=["customer_id", "created_at"]))
    assert r["metrics"]["correct"] and "idx_candidate" in " ".join(r["candidate"]["plan"])
    with pytest.raises(ValueError, match="column"):
        Sandbox().experiment(index(columns=["bad_column"]))


@pytest.mark.parametrize("name", ["analyze", "analyze_holdout", "empty", "indexed"])
def test_analyze_real_stats(name):
    r = Sandbox().experiment(action(AnalyzeTableAction, name, table_id="orders"))
    assert r["metrics"]["correct"] == 1
    assert r["metrics"]["plan_changed"] == float(r["baseline"]["plan"] != r["candidate"]["plan"])
    if name.startswith("analyze"):
        assert r["metrics"]["stats_changed"] == 1
        assert r["stats_before"] != r["stats_after"]
        if r["metrics"]["plan_changed"] == 0:
            # SQLite 3.49.1 may keep idx_orders_created_at because of ORDER BY created_at, id.
            # Refreshing statistics without a plan change must never fabricate performance gain.
            assert r["metrics"]["improved"] == 0
            assert r["metrics"]["performance_conclusive"] == 1.0


@pytest.mark.parametrize(
    "name,success", [("lock", 1), ("lock_holdout", 1), ("permanent_lock", 0), ("orders", 1)]
)
def test_real_lock_retry(name, success):
    r = Sandbox().experiment(retry(name))
    assert r["metrics"]["action_success"] == success
    expected_attempts = 1 if name == "orders" else (2 if success else 3)
    assert r["metrics"]["attempts"] == expected_attempts
    assert r["metrics"]["correct"] == 1


def test_retry_deadline_and_attempt_limit():
    r = Sandbox().experiment(retry("permanent_lock", initial_delay_ms=100, maximum_delay_ms=100))
    assert r["metrics"]["attempts"] == 1
    r = Sandbox().experiment(retry("lock", max_attempts=1))
    assert not r["metrics"]["action_success"]


@pytest.mark.parametrize("name", ["cache", "cache_holdout", "empty"])
def test_cache_real_query_and_invalidation(name):
    r = Sandbox().experiment(action(CacheReadQueryAction, name, query_template_id=QUERY_ID, ttl_seconds=1))
    assert r["metrics"]["cache_hits"] == 15
    assert r["metrics"]["cache_invalidated"] == 1
    assert r["metrics"]["ttl_expired"] == 1
    assert r["metrics"]["correct"] == 1


def test_cache_parameter_isolation_expiry_bounded_concurrency():
    now = [0]
    c = ReadCache(capacity=2, clock=lambda: now[0])
    assert c.read(("db1", 7), 1, lambda: [None, 7]) == (None, 7)
    assert c.read(("db2", 8), 1, list) == ()
    now[0] = 1
    assert c.read(("db1", 7), 1, lambda: [8]) == (8,)
    c.read(("db1", 8), 1, lambda: [9])
    assert len(c.entries) == 2
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: c.read(("db1", 8), 1, lambda: [10]), range(8)))
    assert results == [(9,)] * 8
    c.write(lambda: None)
    assert not c.entries


@pytest.mark.parametrize(
    "payload",
    [
        {"table_id": "orders;DROP TABLE orders"},
        {"fixture_id": "../../secret"},
        {"database_engine": "POSTGRESQL"},
        {"column_ids": ["bad"]},
    ],
)
def test_reject_unregistered_action_target(payload):
    act = index().model_copy(update=payload)
    with pytest.raises(ValueError):
        Sandbox().experiment(act)


def test_schema_reject_arbitrary_sql():
    with pytest.raises(ValidationError):
        TypeAdapter(ActionSpec).validate_python({**index().model_dump(), "sql": "DROP TABLE orders"})


def test_idempotency_and_task_validation():
    sandbox = Sandbox()
    act = index()
    task = task_for(act)
    r = sandbox.execute_action(task, act, "run_1", "key_1")
    assert r.status is ToolExecutionStatus.COMPLETED
    assert sandbox.execute_action(task, act, "run_1", "key_1") == r
    with pytest.raises(ValueError, match="idempotency"):
        sandbox.execute_action(task, act, "run_2", "key_1")
    mismatch = task.model_copy(update={"fixture_id": "fixture_sqlite_empty_v1"})
    assert sandbox.execute_action(mismatch, act, "run_3", "key_2").status is ToolExecutionStatus.REJECTED
    past = task.model_copy(update={"operation_deadline": datetime.now(UTC) - timedelta(seconds=1)})
    assert sandbox.execute_action(past, act, "run_4", "key_3").status is ToolExecutionStatus.TIMEOUT


def test_independent_copies_and_fixed_seed():
    a = Sandbox().experiment(index())
    b = Sandbox().experiment(index())
    assert a["baseline"]["result_hash"] == b["baseline"]["result_hash"]
    assert a["baseline"]["plan"] == b["baseline"]["plan"]


def test_concurrent_same_key_executes_once(monkeypatch):
    import threading

    sandbox = Sandbox()
    gate = threading.Barrier(8)
    executed = []
    actual = sandbox.experiment

    def counted(*args, **kwargs):
        executed.append(1)
        return actual(*args, **kwargs)

    monkeypatch.setattr(sandbox, "experiment", counted)
    act = index()
    task = task_for(act)

    def worker(_):
        gate.wait(timeout=5)
        return sandbox.execute_action(task, act, "run_shared", "key_shared")

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(worker, range(8)))
    assert executed == [1]
    assert all(r == results[0] for r in results)
    # Returned results are deep copies, so one caller cannot poison another.
    results[0].metrics["correct"] = 0
    assert sandbox.execute_action(task, act, "run_shared", "key_shared").metrics["correct"] == 1


def test_concurrent_runs_use_distinct_databases_and_clean_up(tmp_path, monkeypatch):
    import tempfile

    from backend.app.verification import sandbox as module

    directory_factory = tempfile.TemporaryDirectory
    monkeypatch.setattr(
        module.tempfile, "TemporaryDirectory", lambda **kw: directory_factory(dir=tmp_path, **kw)
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        reports = list(pool.map(lambda _: Sandbox().experiment(index()), range(12)))
    assert len({r["baseline"]["result_hash"] for r in reports}) == 1
    assert all(r["baseline"]["plan"] == reports[0]["baseline"]["plan"] for r in reports)
    assert all(r["metrics"]["correct"] == 1 for r in reports)
    assert list(tmp_path.iterdir()) == []


def test_cleanup_on_corrupt_fixture(tmp_path, monkeypatch):
    import tempfile

    from backend.app.verification import sandbox as module

    factory = tempfile.TemporaryDirectory
    monkeypatch.setattr(module.tempfile, "TemporaryDirectory", lambda **kw: factory(dir=tmp_path, **kw))

    def corrupt(fixture, path, deadline):
        path.write_bytes(b"corrupt sqlite file")

    monkeypatch.setattr(module, "create_database", corrupt)
    act = index()
    result = Sandbox().execute_action(task_for(act), act, "run_1", "corrupt")
    assert result.status == ToolExecutionStatus.FAILED
    assert not list(tmp_path.iterdir())


def test_active_fixture_creation_deadline_cleans_files(tmp_path, monkeypatch):
    import tempfile

    from backend.app.verification import sandbox as module

    factory = tempfile.TemporaryDirectory
    monkeypatch.setattr(module.tempfile, "TemporaryDirectory", lambda **kw: factory(dir=tmp_path, **kw))
    monkeypatch.setattr(module, "LIMIT_SECONDS", 0.0001)
    act = index()
    result = Sandbox().execute_action(task_for(act), act, "run_1", "timeout")
    assert result.status == ToolExecutionStatus.TIMEOUT
    assert list(tmp_path.iterdir()) == []


def test_sqlite_progress_handler_interrupts_running_query(tmp_path):
    import time
    from contextlib import closing

    from backend.app.verification.sandbox import _connect

    with (
        closing(_connect(tmp_path / "deadline.sqlite", time.monotonic() + 0.03)) as db,
        pytest.raises(sqlite3.OperationalError, match="interrupt"),
    ):
        db.execute(
            "WITH RECURSIVE c(x) AS (VALUES(0) UNION ALL SELECT x+1 FROM c WHERE x<100000000) SELECT sum(x) FROM c"
        ).fetchone()


def test_cache_during_controlled_write_and_after_failed_callback():
    import threading

    cache = ReadCache()
    value = [1]
    assert cache.read("query", 30, lambda: value) == (1,)
    written = threading.Event()
    reader_entered = threading.Event()
    finish = threading.Event()

    def writer():
        def operation():
            value[0] = 2
            written.set()
            assert finish.wait(timeout=5)

        cache.write(operation)

    def reader():
        assert written.wait(timeout=5)
        reader_entered.set()
        return cache.read("query", 30, lambda: value)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        write = pool.submit(writer)
        read = pool.submit(reader)
        assert reader_entered.wait(timeout=5)
        finish.set()
        write.result(timeout=5)
        assert read.result(timeout=5) == (2,)

    def partial_failure():
        value[0] = 3
        raise RuntimeError("after commit")

    with pytest.raises(RuntimeError):
        cache.write(partial_failure)
    assert cache.read("query", 30, lambda: value) == (3,)


def test_cache_caller_can_reduce_ttl():
    now = [0.0]
    cache = ReadCache(clock=lambda: now[0])
    cache.read("key", 100, lambda: [1])
    now[0] = 3
    assert cache.read("key", 2, lambda: [2]) == (2,)
    with pytest.raises(ValueError, match="TTL"):
        cache.read("key", 0, list)


def test_measurement_queue_honors_deadline():
    from backend.app.verification.sandbox import MEASUREMENT_LOCK

    act = index()
    task = task_for(act).model_copy(
        update={"operation_deadline": datetime.now(UTC) + timedelta(seconds=0.05)}
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool, MEASUREMENT_LOCK:
        result = pool.submit(Sandbox().execute_action, task, act, "queue_run", "queue_key").result(timeout=2)
    assert result.status == ToolExecutionStatus.TIMEOUT
    assert "queue" in result.summary or "deadline" in result.summary
