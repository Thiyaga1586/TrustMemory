"""Versioned, deterministic SQLite workloads. All SQL and identifiers are owned here."""

import hashlib
import json
import random
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from backend.app.contracts.enums import FaultType, TableSizeBand, WorkloadProfile

QUERY_ID = "query_template_orders_lookup"
COLUMNS = ("id", "customer_id", "created_at", "amount")
TABLE = "orders"


@dataclass(frozen=True)
class Fixture:
    fixture_id: str
    workload: WorkloadProfile
    fault: FaultType
    rows: int
    seed: int
    profile: str
    version: str = "1"

    @property
    def checksum(self) -> str:
        payload = {
            **asdict(self),
            "query": self.query,
            "params": self.params,
            "table": TABLE,
            "columns": COLUMNS,
            "generator_version": "1",
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    @property
    def metadata(self) -> dict:
        return {
            **asdict(self),
            "checksum": self.checksum,
            "sqlite_version": sqlite3.sqlite_version,
            "row_count_band": self.row_count_band.value,
            "query_template_id": QUERY_ID,
            "table_ids": [TABLE],
            "columns": list(COLUMNS),
            "query_params": self.params,
            "query_sql": self.query,
        }

    @property
    def row_count_band(self) -> TableSizeBand:
        if self.rows < 1000:
            return TableSizeBand.SMALL
        if self.rows < 100000:
            return TableSizeBand.MEDIUM
        if self.rows < 1000000:
            return TableSizeBand.LARGE
        return TableSizeBand.VERY_LARGE

    @property
    def query(self) -> str:
        condition = " AND created_at >= 1000" if self.profile == "statistics" else ""
        return (
            "SELECT id, customer_id, created_at, amount FROM orders WHERE customer_id = ?"
            + condition
            + " ORDER BY created_at, id"
        )

    @property
    def params(self) -> tuple:
        return (7,)


R, W, M = WorkloadProfile.READ_HEAVY, WorkloadProfile.WRITE_HEAVY, WorkloadProfile.MIXED
S, A, L, C = (
    FaultType.SLOW_QUERY,
    FaultType.STALE_STATISTICS,
    FaultType.LOCK_CONTENTION,
    FaultType.REPEATED_SAFE_READS,
)


def _fixture(name, workload, fault, rows, seed, profile):
    return Fixture(f"fixture_sqlite_{name}_v1", workload, fault, rows, seed, profile)


FIXTURES = {
    f.fixture_id: f
    for f in (
        _fixture("orders", R, S, 16000, 41, "selective"),
        _fixture("orders_holdout", R, S, 24000, 43, "selective"),
        _fixture("write", W, S, 16000, 47, "selective"),
        _fixture("write_holdout", W, S, 21000, 53, "selective"),
        _fixture("analyze", R, A, 16000, 59, "statistics"),
        _fixture("analyze_holdout", R, A, 24000, 61, "statistics"),
        _fixture("lock", M, L, 100, 67, "transient_lock"),
        _fixture("lock_holdout", M, L, 150, 71, "transient_lock"),
        _fixture("permanent_lock", M, L, 100, 73, "permanent_lock"),
        _fixture("cache", R, C, 8000, 79, "selective"),
        _fixture("cache_holdout", R, C, 12000, 83, "selective"),
        _fixture("low_selectivity", R, S, 12000, 89, "low_selectivity"),
        _fixture("indexed", R, S, 16000, 97, "indexed"),
        _fixture("empty", R, S, 0, 101, "selective"),
    )
}
HOLDOUTS = {
    f"fixture_sqlite_{name}_v1": f"fixture_sqlite_{name}_holdout_v1"
    for name in ("orders", "write", "analyze", "lock", "cache")
}


def get_fixture(fixture_id: str) -> Fixture:
    try:
        return FIXTURES[fixture_id]
    except KeyError:
        raise ValueError("Unregistered SQLite fixture") from None


def holdout_for(fixture_id: str) -> str | None:
    return HOLDOUTS.get(fixture_id) or next(
        (target for target, holdout in HOLDOUTS.items() if holdout == fixture_id), None
    )


def create_database(fixture: Fixture, path: Path, deadline: float | None = None) -> None:
    """Generate the source database; callers copy it for independent experiments."""
    rng = random.Random(fixture.seed)
    with closing(sqlite3.connect(path)) as db, db:
        if deadline is not None:
            if deadline <= time.monotonic():
                raise TimeoutError("Fixture creation deadline expired")
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 500)
        db.execute(
            "CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, created_at INTEGER, amount INTEGER)"
        )

        def rows():
            for i in range(fixture.rows):
                if deadline is not None and i % 256 == 0 and time.monotonic() >= deadline:
                    raise TimeoutError("Fixture creation deadline expired")
                customer = 7 if fixture.profile == "low_selectivity" else rng.randrange(1000)
                if i % 173 == 0:
                    customer = None
                yield (i + 1, customer, rng.randrange(3000), rng.randrange(10000) if i % 103 else None)

        db.executemany("INSERT INTO orders VALUES (?,?,?,?)", rows())
        if fixture.profile in ("indexed", "statistics"):
            db.execute("CREATE INDEX idx_orders_existing ON orders(customer_id)")
        if fixture.profile == "statistics":
            db.execute("CREATE INDEX idx_orders_created_at ON orders(created_at)")
            db.execute("ANALYZE")
            # Deliberately stale/incorrect planner estimate, refreshed by ANALYZE.
            db.execute(
                "UPDATE sqlite_stat1 SET stat = ? WHERE idx = 'idx_orders_existing'",
                (f"{fixture.rows} {fixture.rows}",),
            )
            db.execute("ANALYZE sqlite_schema")
