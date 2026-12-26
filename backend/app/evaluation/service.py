"""Isolated benchmark service shared by CLI and HTTP entry points."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import closing
from pathlib import Path

from .dataset import DATASET_PATH, load_dataset
from .report import export_report
from .runner import POLICY, run_benchmark

DEFAULT_ROOT = DATASET_PATH.parent.parent / "evaluation"


def root_directory() -> Path:
    return Path(os.environ.get("TRUSTMEMORY_EVALUATION_PATH", str(DEFAULT_ROOT))).resolve()


def run_id_for(key: str | None) -> str:
    return "benchmark_" + (hashlib.sha256(key.encode()).hexdigest()[:32] if key else uuid.uuid4().hex)


def execute_benchmark(root: Path, run_id: str, policy_version: str = POLICY) -> dict:
    from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
    from backend.app.memory.api.services import MemoryServices
    from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
    from backend.app.verification.service import RealVerifier

    if not re.fullmatch(r"benchmark_[a-f0-9]{32}", run_id):
        raise ValueError("Invalid benchmark identifier")
    root.mkdir(parents=True, exist_ok=True)
    out = root / run_id
    # SQLite releases the write lock if a worker crashes. This serializes heavy runs
    # across multiple server processes and prevents duplicate same-key execution.
    # A measured full run can exceed two minutes on a busy laptop. Bound admission
    # waiting at ten minutes so a duplicate caller can receive the completed report.
    with closing(sqlite3.connect(root / ".coordinator.sqlite3", timeout=600)) as coordination:
        coordination.execute("BEGIN IMMEDIATE")
        if (out / "report.json").is_file():
            previous = json.loads((out / "report.json").read_text())
            if previous["config"]["policy_version"] != policy_version:
                raise ValueError("Benchmark idempotency key was already used with a different policy version")
            return previous
        if policy_version != POLICY:
            raise ValueError("Unsupported verification policy version for this benchmark")
        dataset, checksum = load_dataset()
        # Keep evidence separate from transient benchmark memory; published evidence can
        # be inspected after the benchmark has completed and the process has restarted.
        evidence_path = root / "evidence" / f"{run_id}.sqlite3"
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".ps12-benchmark-", dir=evidence_path.parent) as workspace:
            services = MemoryServices.from_database(
                MemoryDatabase(MemoryDatabaseSettings(path=Path(workspace) / "memory.sqlite3")),
                policy_version=policy_version,
                strict_eligibility=True,
            )
            memory = LiveMemoryAdapter(services)
            staged_store = Path(workspace) / "evidence.sqlite3"
            verifier = RealVerifier(policy_version=policy_version, evidence_path=staged_store)
            result = run_benchmark(
                dataset, checksum, verifier, memory, run_id=run_id, policy_version=policy_version
            )
            from .longitudinal import REGIMES, SEEDS, run_longitudinal

            result["expanded_population"] = run_longitudinal(
                dataset, verifier, Path(workspace) / "population", run_id
            )
            population_archive = root / "population_memory" / run_id
            population_archive.parent.mkdir(parents=True, exist_ok=True)
            # Archive consistent database snapshots, including committed WAL pages.
            staged_archive = Path(workspace) / "archive"
            staged_archive.mkdir()
            for database in (
                Path(workspace) / "population" / f"{seed}_{regime}.sqlite3"
                for seed in SEEDS
                for regime in REGIMES
            ):
                with (
                    closing(sqlite3.connect(database)) as source,
                    closing(sqlite3.connect(staged_archive / database.name)) as target,
                ):
                    source.backup(target)
            if population_archive.exists():
                shutil.rmtree(population_archive)  # orphan from an incomplete run, never a published report
            os.rename(staged_archive, population_archive)
            result["expanded_population"]["memory_archive"] = f"population_memory/{run_id}"
            result["config"]["evidence_store"] = evidence_path.name
            os.replace(staged_store, evidence_path)
        export_report(result, out)
        return result
