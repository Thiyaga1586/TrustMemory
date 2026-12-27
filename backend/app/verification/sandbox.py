"""Real SQLite experiments on disposable copies, with typed action targets."""

import hashlib
import json
import shutil
import sqlite3
import statistics
import tempfile
import threading
import time
from contextlib import ExitStack, closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import TypeAdapter

from backend.app.contracts.actions import ActionSpec, ToolExecutionResult
from backend.app.contracts.enums import ActionName, DatabaseEngine, ProviderMode, ToolExecutionStatus
from backend.app.contracts.tasks import TaskContext
from backend.app.ports.base import DependencyDescriptor

from .cache import ReadCache
from .fixtures import COLUMNS, QUERY_ID, TABLE, create_database, get_fixture

VERSION = "sqlite-sandbox-1.0"
LIMIT_SECONDS = 10.0
ACTION_ADAPTER = TypeAdapter(ActionSpec)
MEASUREMENT_LOCK = threading.RLock()


def _hash(rows):
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def _connect(path, deadline):
    if time.monotonic() >= deadline:
        raise TimeoutError("Sandbox deadline expired")
    db = sqlite3.connect(path, timeout=0)
    db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 500)
    return db


def _measure(db, fixture, repeats=15):
    for _ in range(3):
        db.execute(fixture.query, fixture.params).fetchall()
    samples = []
    for _ in range(repeats):
        start = time.perf_counter_ns()
        rows = db.execute(fixture.query, fixture.params).fetchall()
        samples.append((time.perf_counter_ns() - start) / 1e6)
    return {
        "samples_ms": samples,
        "median_ms": statistics.median(samples),
        "min_ms": min(samples),
        "max_ms": max(samples),
        "result_hash": _hash(rows),
        "row_count": len(rows),
        "plan": [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + fixture.query, fixture.params)],
    }


def _write_cost(db):
    times = []
    values = [(i % 1000, i, i) for i in range(500)]
    for _ in range(5):
        db.execute("SAVEPOINT write_test")
        start = time.perf_counter_ns()
        db.executemany("INSERT INTO orders(customer_id,created_at,amount) VALUES (?,?,?)", values)
        times.append((time.perf_counter_ns() - start) / 1e6)
        db.execute("ROLLBACK TO write_test")
        db.execute("RELEASE write_test")
    return times


def _stats(db):
    if db.execute("SELECT count(*) FROM sqlite_schema WHERE name='sqlite_stat1'").fetchone()[0]:
        return db.execute("SELECT tbl,idx,stat FROM sqlite_stat1 ORDER BY idx").fetchall()
    return []


def _validate(action, fixture, task):
    if action.database_engine is not DatabaseEngine.SQLITE:
        raise ValueError("Only SQLite fixtures are executable")
    if getattr(action, "table_id", TABLE) != TABLE:
        raise ValueError("Unregistered table")
    if any(c not in COLUMNS for c in getattr(action, "column_ids", [])):
        raise ValueError("Unregistered column")
    if getattr(action, "query_template_id", QUERY_ID) != QUERY_ID:
        raise ValueError("Unregistered read query")
    if task is not None:
        if task.database_engine is not DatabaseEngine.SQLITE or task.fixture_id != action.fixture_id:
            raise ValueError("Task and action fixture/engine mismatch")
        if task.query_template_id != QUERY_ID or set(task.table_ids) != {TABLE}:
            raise ValueError("Task catalogue mismatch")
        if task.workload_profile != fixture.workload or task.fault_type != fixture.fault:
            raise ValueError("Task workload/fault mismatch")
        if task.row_count_band != fixture.row_count_band or task.database_version != sqlite3.sqlite_version:
            raise ValueError("Task row count band or SQLite version mismatch")
        if task.operation_deadline is not None and task.operation_deadline <= datetime.now(UTC):
            raise TimeoutError("Task deadline expired")


def _retry(path, fixture, action, deadline):
    """Acquire the real conflicting write lock before starting retries."""
    lock = _connect(path, deadline)
    try:
        db = _connect(path, deadline)
    except BaseException:
        lock.close()
        raise
    events = []
    acquired = False
    try:
        if fixture.profile in ("transient_lock", "permanent_lock"):
            lock.execute("BEGIN IMMEDIATE")
            acquired = True
        start = time.monotonic()
        own_deadline = min(deadline, start + action.deadline_ms / 1000)
        for attempt in range(1, action.max_attempts + 1):
            if time.monotonic() >= own_deadline:
                break
            try:
                db.execute("BEGIN IMMEDIATE")
                db.execute("UPDATE orders SET amount = COALESCE(amount, 0) + 1 WHERE id = 1")
                db.commit()
                events.append({"attempt": attempt, "outcome": "success"})
                return True, events, (time.monotonic() - start) * 1000
            except sqlite3.OperationalError as exc:
                db.rollback()
                if getattr(exc, "sqlite_errorcode", None) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise
                event = {"attempt": attempt, "outcome": "locked"}
                events.append(event)
                # Explicit synchronization: release after the first proven lock error.
                # The transient lock is deterministic without races or scheduler sleeps.
                if acquired and fixture.profile == "transient_lock":
                    lock.rollback()
                    acquired = False
                if attempt == action.max_attempts:
                    break
                delay = min(action.initial_delay_ms * 2 ** (attempt - 1), action.maximum_delay_ms) / 1000
                if time.monotonic() + delay >= own_deadline:
                    break
                event["delay_ms"] = delay * 1000
                time.sleep(delay)
        return False, events, (time.monotonic() - start) * 1000
    finally:
        lock.rollback()
        lock.close()
        db.close()


def _cache_experiment(db, fixture, action):
    baseline = _measure(db, fixture)
    clock = [0.0]
    cache = ReadCache(clock=lambda: clock[0])
    key = (fixture.fixture_id, QUERY_ID, fixture.params)
    loader = lambda: db.execute(fixture.query, fixture.params).fetchall()
    first = cache.read(key, action.ttl_seconds, loader)
    samples = []
    for _ in range(15):
        start = time.perf_counter_ns()
        cached = cache.read(key, action.ttl_seconds, loader)
        samples.append((time.perf_counter_ns() - start) / 1e6)
    correct = _hash(first) == baseline["result_hash"] == _hash(cached)
    clock[0] = float(action.ttl_seconds)
    misses_before = cache.misses
    cache.read(key, action.ttl_seconds, loader)
    expired = cache.misses == misses_before + 1
    inserted_id = []

    def insert():
        cursor = db.execute(
            "INSERT INTO orders(customer_id,created_at,amount) VALUES (?,?,?)", (fixture.params[0], 0, 991)
        )
        inserted_id.append(cursor.lastrowid)
        db.commit()

    cache.write(insert)
    updated = cache.read(key, action.ttl_seconds, loader)
    insert_valid = updated != cached and updated == tuple(loader())

    def update():
        db.execute("UPDATE orders SET amount=? WHERE id=?", (992, inserted_id[0]))
        db.commit()

    cache.write(update)
    modified = cache.read(key, action.ttl_seconds, loader)
    update_valid = modified != updated and modified == tuple(loader())

    def delete():
        db.execute("DELETE FROM orders WHERE id=?", (inserted_id[0],))
        db.commit()

    cache.write(delete)
    deleted = cache.read(key, action.ttl_seconds, loader)
    delete_valid = deleted == cached == tuple(loader())
    invalidated = insert_valid and update_valid and delete_valid
    return (
        baseline,
        {
            "samples_ms": samples,
            "median_ms": statistics.median(samples),
            "result_hash": _hash(cached),
            "plan": baseline["plan"],
            "row_count": len(cached),
        },
        correct and invalidated and expired,
        {
            "cache_hits": cache.hits,
            "cache_misses": cache.misses,
            "cache_invalidated": float(invalidated),
            "ttl_expired": float(expired),
            "insert_invalidated": float(insert_valid),
            "update_invalidated": float(update_valid),
            "delete_invalidated": float(delete_valid),
        },
    )


def run_experiment(action, *, task=None, fixture_id=None):
    action = ACTION_ADAPTER.validate_python(action.model_dump() if hasattr(action, "model_dump") else action)
    fixture = get_fixture(fixture_id or action.fixture_id)
    _validate(action, fixture, task)
    deadline = time.monotonic() + LIMIT_SECONDS
    if task and task.operation_deadline:
        deadline = min(
            deadline, time.monotonic() + (task.operation_deadline - datetime.now(UTC)).total_seconds()
        )
    # Serialize host measurements to avoid concurrent fixture runs distorting timings.
    if not MEASUREMENT_LOCK.acquire(timeout=max(0.0, deadline - time.monotonic())):
        raise TimeoutError("Sandbox measurement queue deadline expired")
    try:
        return _run_experiment(action, fixture, deadline)
    finally:
        MEASUREMENT_LOCK.release()


def _run_experiment(action, fixture, deadline):
    detail = {
        "fixture": fixture.metadata,
        "action": action.model_dump(mode="json"),
        "observations": [],
        "metrics": {},
    }
    metrics = detail["metrics"]
    with tempfile.TemporaryDirectory(prefix="trustmemory-fixture-") as temporary:
        source = Path(temporary) / "source.sqlite"
        baseline_path = Path(temporary) / "baseline.sqlite"
        candidate_path = Path(temporary) / "candidate.sqlite"
        create_database(fixture, source, deadline)
        shutil.copyfile(source, baseline_path)
        shutil.copyfile(source, candidate_path)
        with ExitStack() as connections:
            baseline_db = connections.enter_context(closing(_connect(baseline_path, deadline)))
            candidate_db = connections.enter_context(closing(_connect(candidate_path, deadline)))
            baseline = _measure(baseline_db, fixture)
            success = True
            if action.action_id == ActionName.RETRY_WITH_BACKOFF:
                baseline_db.close()
                candidate_db.close()
                baseline_action = action.model_copy(update={"max_attempts": 1})
                base_success, base_events, _base_ms = _retry(
                    baseline_path, fixture, baseline_action, deadline
                )
                success, events, elapsed_ms = _retry(candidate_path, fixture, action, deadline)
                with closing(_connect(candidate_path, deadline)) as db:
                    candidate = _measure(db, fixture)
                    candidate_value = db.execute("SELECT amount FROM orders WHERE id=1").fetchone()
                with closing(_connect(source, deadline)) as db:
                    source_value = db.execute("SELECT amount FROM orders WHERE id=1").fetchone()
                expected_value = ((source_value[0] or 0) + 1,) if success and source_value else source_value
                effect_correct = candidate_value == expected_value
                detail["retry_write_check"] = {
                    "before": source_value,
                    "after": candidate_value,
                    "expected": expected_value,
                    "correct": effect_correct,
                }
                metrics.update(
                    {
                        "attempts": len(events),
                        "retry_elapsed_ms": elapsed_ms,
                        "baseline_operation_success": float(base_success),
                    }
                )
                detail.update({"baseline_attempts": base_events, "candidate_attempts": events})
                improved = success and not base_success
                correct = baseline["result_hash"] == candidate["result_hash"] and effect_correct
            elif action.action_id == ActionName.CACHE_READ_QUERY:
                _, candidate, correct, cache_metrics = _cache_experiment(candidate_db, fixture, action)
                metrics.update(cache_metrics)
                improved = bool(cache_metrics["cache_hits"] and correct)
            else:
                before_stats = _stats(baseline_db)
                baseline_write = _write_cost(baseline_db)
                start = time.perf_counter_ns()
                if action.action_id == ActionName.CREATE_INDEX:
                    columns = ",".join('"' + c + '"' for c in action.column_ids)
                    existing = [
                        tuple(row[2] for row in candidate_db.execute(f"PRAGMA index_info('{idx[1]}')"))
                        for idx in candidate_db.execute("PRAGMA index_list('orders')")
                    ]
                    if tuple(action.column_ids) in existing:
                        detail["observations"].append("Equivalent index already present")
                    else:
                        candidate_db.execute(f"CREATE INDEX idx_candidate ON orders ({columns})")
                else:
                    candidate_db.execute("ANALYZE orders")
                candidate_db.commit()
                metrics["action_cost_ms"] = (time.perf_counter_ns() - start) / 1e6
                candidate = _measure(candidate_db, fixture)
                candidate_write = _write_cost(candidate_db)
                ratio = statistics.median(candidate_write) / max(statistics.median(baseline_write), 1e-9)
                metrics["write_overhead_ratio"] = ratio
                metrics["stats_changed"] = float(before_stats != _stats(candidate_db))
                detail.update(
                    {
                        "stats_before": before_stats,
                        "stats_after": _stats(candidate_db),
                        "baseline_write_samples_ms": baseline_write,
                        "candidate_write_samples_ms": candidate_write,
                    }
                )
                correct = baseline["result_hash"] == candidate["result_hash"]
                # Compare robust middle ranges so isolated scheduler spikes do not prove gains.
                baseline_q = statistics.quantiles(baseline["samples_ms"], n=4)
                candidate_q = statistics.quantiles(candidate["samples_ms"], n=4)
                improvement_margin = max(0.005, baseline["median_ms"] * 0.15)
                improved = (
                    candidate["median_ms"] < baseline["median_ms"] - improvement_margin
                    and candidate_q[2] < baseline_q[0]
                )
                metrics["performance_conclusive"] = float(
                    improved or baseline_q[2] < candidate_q[0] or baseline["plan"] == candidate["plan"]
                )
                if fixture.workload.value == "WRITE_HEAVY" and ratio > 1.10:
                    improved = False
            detail.update({"baseline": baseline, "candidate": candidate})
            metrics.update(
                {
                    "baseline_ms": baseline["median_ms"],
                    "candidate_ms": candidate["median_ms"],
                    "speedup": baseline["median_ms"] / max(candidate["median_ms"], 1e-9),
                    "correct": float(correct),
                    "improved": float(improved and correct),
                    "action_success": float(success),
                    "plan_changed": float(baseline["plan"] != candidate["plan"]),
                }
            )
            detail["status"] = (
                ToolExecutionStatus.COMPLETED.value if success else ToolExecutionStatus.FAILED.value
            )
            detail["observations"].append(
                f"SQLite fixture {fixture.fixture_id}: correctness={correct}, benefit={improved}"
            )
            if time.monotonic() >= deadline:
                raise TimeoutError("Sandbox deadline expired")
            return detail


def _ordered_metrics(metrics):
    primary = ("correct", "improved", "action_success", "baseline_ms", "candidate_ms", "speedup")
    return {**{name: metrics[name] for name in primary if name in metrics}, **metrics}


class Sandbox:
    def __init__(self):
        self._lock = threading.RLock()
        self._results = {}

    def describe(self):
        return DependencyDescriptor(
            dependency="action_executor",
            implementation=VERSION,
            mode=ProviderMode.LIVE,
            is_simulated=False,
            notes="SQLite disposable fixture experiments",
        )

    def experiment(self, action, fixture_id=None, task=None):
        return run_experiment(action, fixture_id=fixture_id, task=task)

    def execute_action(self, task: TaskContext, action: ActionSpec, run_id: str, idempotency_key: str):
        fingerprint = (task.model_dump_json(), action.model_dump_json(), run_id)
        with self._lock:
            prior = self._results.get(idempotency_key)
            if prior:
                if prior[0] != fingerprint:
                    raise ValueError("Conflicting idempotency key")
                return prior[1].model_copy(deep=True)
            start = datetime.now(UTC)
            code = None
            try:
                detail = self.experiment(action, task=task)
                status = ToolExecutionStatus(detail["status"])
                if status is not ToolExecutionStatus.COMPLETED:
                    code = "ACTION_UNSUCCESSFUL"
            except (ValueError, TimeoutError, sqlite3.Error) as exc:
                status = (
                    ToolExecutionStatus.REJECTED
                    if isinstance(exc, ValueError)
                    else (
                        ToolExecutionStatus.TIMEOUT
                        if isinstance(exc, TimeoutError)
                        or getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT
                        else ToolExecutionStatus.FAILED
                    )
                )
                detail = {"observations": [str(exc)[:220]], "metrics": {}}
                code = "INVALID_TARGET" if status is ToolExecutionStatus.REJECTED else "EXECUTION_FAILED"
            result = ToolExecutionResult(
                result_id="result_" + uuid4().hex,
                action_id=action.action_id,
                run_id=run_id,
                task_id=task.task_id,
                fixture_id=task.fixture_id,
                status=status,
                simulated=False,
                verifier_mode=ProviderMode.LIVE,
                executor_version=VERSION,
                summary=detail["observations"][0][:240],
                observations=detail["observations"][:12],
                metrics=dict(list(_ordered_metrics(detail["metrics"]).items())[:12]),
                started_at=start,
                completed_at=datetime.now(UTC),
                error_code=code,
                error_message=detail["observations"][0][:240] if code else None,
                idempotency_key=idempotency_key,
            )
            if len(self._results) >= 1024:
                self._results.pop(next(iter(self._results)))
            self._results[idempotency_key] = (fingerprint, result)
            return result.model_copy(deep=True)
