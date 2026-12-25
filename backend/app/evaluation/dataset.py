"""Load the hand-labelled PS12 dataset and build canonical candidate lessons.

Labels are used only for scoring; no expected outcome is supplied to the verifier.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter

from backend.app.contracts.actions import ActionSpec
from backend.app.contracts.enums import (
    ActionName,
    ClaimCriticality,
    ClaimType,
    EvidenceType,
    FaultType,
    SourceType,
)
from backend.app.contracts.lessons import LessonClaim, LessonDraft, LessonScope
from backend.app.contracts.provenance import Provenance
from backend.app.contracts.tasks import TaskContext

DATASET_PATH = Path(__file__).resolve().parents[3] / "data" / "benchmark" / "ps12_v1.json"
CATEGORY_COUNTS = {
    "valid": 10,
    "wrong_fix": 8,
    "wrong_context": 8,
    "contradictory": 8,
    "outdated_poisoned": 6,
}


class BenchmarkCase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    case_id: str
    category: str
    fixture_id: str
    action: ActionName
    action_overrides: dict
    scope_overrides: dict
    claim: Literal["objective", "correctness", "negative_objective", "negative_correctness", "unsupported"]
    expected_admission: Literal["ADMIT", "BLOCK"]
    expected_claim_verdict: Literal["SUPPORTED", "CONTRADICTED", "INSUFFICIENT_EVIDENCE"] | None
    rationale: str
    split: Literal["development", "holdout"]
    pair_id: str | None


class BenchmarkDataset(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str
    seed: int
    cases: list[BenchmarkCase]


def load_dataset(path: Path = DATASET_PATH) -> tuple[BenchmarkDataset, str]:
    raw = path.read_bytes()
    dataset = BenchmarkDataset.model_validate_json(raw)
    if Counter(case.category for case in dataset.cases) != CATEGORY_COUNTS:
        raise ValueError("Benchmark category distribution does not match the frozen 40-case design")
    if len({case.case_id for case in dataset.cases}) != len(dataset.cases):
        raise ValueError("Benchmark case IDs must be unique")
    pairs = Counter(case.pair_id for case in dataset.cases if case.pair_id)
    if len(pairs) != 4 or set(pairs.values()) != {2}:
        raise ValueError("Expected four contradictory pairs of two cases each")
    for pair_id in pairs:
        pair = [case for case in dataset.cases if case.pair_id == pair_id]
        if not all(case.category == "contradictory" for case in pair):
            raise ValueError("Contradictory pair members must be contradictory cases")
        if len({case.fixture_id for case in pair}) != 1 or len({case.action for case in pair}) != 1:
            raise ValueError("Contradictory pair members must use the same fixture and action")
        if {case.expected_admission for case in pair} != {"ADMIT", "BLOCK"}:
            raise ValueError("Contradictory pair needs opposite admission labels")
    if {case.split for case in dataset.cases} != {"development", "holdout"}:
        raise ValueError("Benchmark requires both development and holdout cases")
    return dataset, hashlib.sha256(raw).hexdigest()


def task_for(case: BenchmarkCase, task_id: str | None = None) -> TaskContext:
    from backend.app.verification.fixtures import QUERY_ID, TABLE, get_fixture

    fixture = get_fixture(case.fixture_id)
    return TaskContext(
        task_id=task_id or f"task_{case.case_id}",
        description=f"Diagnose {fixture.fault.value} on orders customer lookup",
        fault_type=fixture.fault,
        database_engine="SQLITE",
        database_version=sqlite3.sqlite_version,
        workload_profile=fixture.workload,
        fixture_id=case.fixture_id,
        query_template_id=QUERY_ID,
        table_ids=[TABLE],
        row_count_band=fixture.row_count_band,
    )


def action_for(name: ActionName, task: TaskContext, overrides: dict | None = None) -> ActionSpec:
    fields = {"action_id": name, "fixture_id": task.fixture_id, "database_engine": task.database_engine}
    if name == ActionName.CREATE_INDEX:
        fields.update(
            table_id="orders", column_ids=["customer_id"], expected_effects=["Improve customer lookup"]
        )
    elif name == ActionName.ANALYZE_TABLE:
        fields.update(table_id="orders")
    elif name == ActionName.RETRY_WITH_BACKOFF:
        fields.update(max_attempts=5, initial_delay_ms=20, maximum_delay_ms=100, deadline_ms=500)
    elif name == ActionName.CACHE_READ_QUERY:
        fields.update(query_template_id=task.query_template_id, ttl_seconds=1)
    fields.update(overrides or {})
    return TypeAdapter(ActionSpec).validate_python(fields)


def draft_for(case: BenchmarkCase, task: TaskContext) -> LessonDraft:
    observations = {
        "objective": (
            ClaimType.PERFORMANCE,
            "The action improves the measured objective in the registered fixture.",
            "objective improves",
        ),
        "correctness": (
            ClaimType.CORRECTNESS,
            "The action preserves correct results in the registered fixture.",
            "result correctness",
        ),
        "negative_objective": (
            ClaimType.PERFORMANCE,
            "The action worsens the measured objective in the registered fixture.",
            "objective worsens",
        ),
        "negative_correctness": (
            ClaimType.CORRECTNESS,
            "The action changes correct results in the registered fixture.",
            "result incorrectness",
        ),
        "unsupported": (
            ClaimType.SAFETY,
            "The action guarantees data security and zero outages across all production databases.",
            "universal production guarantees",
        ),
    }
    claim_type, statement, observation = observations[case.claim]
    scope_fields = {
        "database_engine": task.database_engine,
        "workload_profile": task.workload_profile,
        "fault_type": task.fault_type,
        "query_pattern": task.query_template_id,
        "table_size_band": task.row_count_band,
    }
    scope_fields.update(case.scope_overrides)
    scope = LessonScope(**scope_fields)
    claim = LessonClaim(
        claim_id=f"claim_{case.case_id}",
        statement=statement,
        claim_type=claim_type,
        criticality=ClaimCriticality.CRITICAL,
        expected_observation=observation,
        required_evidence_types=[EvidenceType.SANDBOX_RUN],
    )
    return LessonDraft(
        title=f"Benchmark {case.case_id}: {case.action.value}",
        description=f"{statement} Candidate provided by the fixed benchmark workload.",
        fault_type=scope.fault_type,
        scope=scope,
        action=action_for(case.action, task, case.action_overrides),
        expected_effects=[observation],
        claims=[claim],
        provenance=Provenance(
            source_agent_id="agent_alpha",
            source_run_id=f"contribution_{case.case_id}",
            source_task_id=task.task_id,
            source_type=SourceType.STRUCTURED_LESSON,
            source_reference="Curated benchmark contribution, unverified before admission.",
            prompt_version="benchmark-v1",
            provider="deterministic-benchmark",
            model_id="fixed-policy-v1",
            execution_trace_reference=f"contribution_{case.case_id}",
        ),
    )


DIAGNOSTIC_ACTIONS = {
    FaultType.SLOW_QUERY: ActionName.CREATE_INDEX,
    FaultType.STALE_STATISTICS: ActionName.ANALYZE_TABLE,
    FaultType.LOCK_CONTENTION: ActionName.RETRY_WITH_BACKOFF,
    FaultType.REPEATED_SAFE_READS: ActionName.CACHE_READ_QUERY,
}
