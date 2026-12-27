#!/usr/bin/env python3
"""Isolated Alpha-to-Beta cold-start knowledge-transfer experiment.

Uses real persistent SQLite memory (Member 2) and real SQLite verification/sandbox
(Member 3) in a fresh disposable workspace directory. Never touches default
``data/memory/`` or ``data/verification/``.

Provider mode is recorded honestly from settings (``LIVE`` when credentials are
configured, ``FAKE`` when running offline deterministic reasoning).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.contracts.actions import CreateIndexAction
from backend.app.contracts.enums import (
    ClaimCriticality,
    ClaimType,
    DatabaseEngine,
    EvidenceType,
    FaultType,
    LessonLifecycleStatus,
    SourceType,
    TableSizeBand,
    WorkloadProfile,
)
from backend.app.contracts.lessons import LessonClaim, LessonDraft, LessonScope
from backend.app.contracts.modes import Mode1Request, Mode2Request
from backend.app.contracts.provenance import Provenance
from backend.app.contracts.tasks import TaskContext
from backend.app.core.config import Settings
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
from backend.app.orchestration.dependency_container import build_container
from backend.app.verification.fixtures import get_fixture
from backend.app.verification.service import RealVerifier


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8", newline="\n")


def _count_episodes(services: MemoryServices, agent_id: str) -> int:
    return len(services.episodes.list_episodes(agent_id=agent_id, limit=100))


def _count_lessons(services: MemoryServices) -> int:
    return len(services.lessons.list_lessons(limit=100))


def _build_services(root: Path, settings: Settings) -> tuple[MemoryServices, RealVerifier]:
    memory = MemoryServices.from_database(
        MemoryDatabase(MemoryDatabaseSettings(path=root / "memory.sqlite3")),
        policy_version=settings.verification_policy_version,
        strict_eligibility=True,
    )
    verifier = RealVerifier(
        policy_version=settings.verification_policy_version,
        evidence_path=root / "evidence.sqlite3",
    )
    return memory, verifier


def _make_task(fixture_id: str, task_id: str, *, fake_scenario: str | None = None) -> TaskContext:
    fixture = get_fixture(fixture_id)
    metadata: dict[str, str] = {"experiment": "live-cold-transfer"}
    if fake_scenario:
        metadata["fake_scenario"] = fake_scenario
    return TaskContext(
        task_id=task_id,
        description=(
            f"Optimize {fixture.fault.value} on SQLite fixture {fixture.fixture_id} "
            f"using only registered table orders and query template {fixture.metadata['query_template_id']}."
        ),
        fault_type=fixture.fault,
        database_engine=DatabaseEngine.SQLITE,
        database_version=sqlite3.sqlite_version,
        workload_profile=fixture.workload,
        fixture_id=fixture.fixture_id,
        query_template_id=fixture.metadata["query_template_id"],
        table_ids=["orders"],
        row_count_band=fixture.row_count_band,
        task_metadata=metadata,
    )


def run_experiment(output_dir: Path, *, llm_provider: str = "fake") -> dict[str, Any]:
    if output_dir.exists():
        for name in ("memory.sqlite3", "memory.sqlite3-wal", "memory.sqlite3-shm", "evidence.sqlite3", "evidence.sqlite3-wal", "evidence.sqlite3-shm"):
            target = output_dir / name
            if target.exists():
                target.unlink()
    output_dir.mkdir(parents=True, exist_ok=True)

    settings = Settings.from_env(
        {
            "APP_ENV": "test",
            "DEPENDENCY_MODE": "live",
            "LLM_PROVIDER": llm_provider,
            "ALLOW_SIMULATED_DEPENDENCIES": "false",
        }
    )
    memory, verifier = _build_services(output_dir, settings)
    container = build_container(settings, memory=LiveMemoryAdapter(memory), verifier=verifier)

    provider_desc = container.provider.describe()
    initial_state = {
        "provider_implementation": provider_desc.implementation,
        "provider_mode": provider_desc.mode.value,
        "provider_is_simulated": provider_desc.is_simulated,
        "memory_implementation": container.memory.describe().implementation,
        "memory_is_simulated": container.memory.describe().is_simulated,
        "verifier_implementation": container.verifier.describe().implementation,
        "verifier_is_simulated": container.verifier.describe().is_simulated,
        "sqlite_version": sqlite3.sqlite_version,
        "policy_version": settings.verification_policy_version,
        "alpha_private_experience_count": _count_episodes(memory, "agent_alpha"),
        "beta_private_experience_count": _count_episodes(memory, "agent_beta"),
        "shared_lesson_count": _count_lessons(memory),
    }
    _write_json(output_dir / "initial_state.json", initial_state)
    assert initial_state["beta_private_experience_count"] == 0
    assert initial_state["shared_lesson_count"] == 0

    # 1. Alpha independently discovers and executes create_index on fixture_sqlite_orders_v1.
    alpha_task = _make_task(
        "fixture_sqlite_orders_v1",
        "task_cold_transfer_alpha",
        fake_scenario="good_slow_query_diagnosis" if settings.use_fake_provider else None,
    )
    alpha_result = container.mode_service.solve_and_verify(
        Mode2Request(task=alpha_task, agent_id="agent_alpha", idempotency_key="cold_transfer_alpha_001")
    )
    _write_json(output_dir / "alpha_run.json", alpha_result.model_dump(mode="json"))
    if alpha_result.candidate is not None:
        _write_json(output_dir / "candidate_lesson.json", alpha_result.candidate.model_dump(mode="json"))
    if alpha_result.verification_report is not None:
        _write_json(output_dir / "verification_report.json", alpha_result.verification_report.model_dump(mode="json"))
        ev_dir = output_dir / "evidence"
        ev_dir.mkdir(exist_ok=True)
        for item in verifier.store.list_evidence(alpha_result.verification_report.verification_id):
            ev_id = item["record"]["evidence_id"]
            _write_json(ev_dir / f"{ev_id}.json", item)

    alpha_lesson = alpha_result.candidate
    memory_admission = {
        "lesson_id": alpha_lesson.lesson_id if alpha_lesson else None,
        "lesson_version": alpha_lesson.version if alpha_lesson else None,
        "lifecycle_status": alpha_result.lifecycle_status.value if alpha_result.lifecycle_status else None,
        "verification_id": alpha_result.verification_report.verification_id if alpha_result.verification_report else None,
        "fixture_id": alpha_task.fixture_id,
        "fixture_checksum": get_fixture(alpha_task.fixture_id).checksum,
        "policy_version": settings.verification_policy_version,
        "authority": alpha_lesson.authority if alpha_lesson else None,
        "alpha_private_experience_count_after": _count_episodes(memory, "agent_alpha"),
        "beta_private_experience_count_before_beta": _count_episodes(memory, "agent_beta"),
    }
    _write_json(output_dir / "memory_admission.json", memory_admission)
    assert memory_admission["beta_private_experience_count_before_beta"] == 0

    # 2. Genuinely cold Beta retrieves StarterPack and runs a compatible task.
    beta_task = _make_task(
        "fixture_sqlite_orders_v1",
        "task_cold_transfer_beta",
        fake_scenario="use_retrieved_lesson" if settings.use_fake_provider else None,
    )
    beta_pack = container.memory.build_starter_pack("agent_beta", beta_task)
    _write_json(output_dir / "beta_starter_pack.json", beta_pack.model_dump(mode="json"))
    beta_result = container.mode_service.solve_and_verify(
        Mode2Request(task=beta_task, agent_id="agent_beta", idempotency_key="cold_transfer_beta_001")
    )
    _write_json(output_dir / "beta_run.json", beta_result.model_dump(mode="json"))
    _write_json(
        output_dir / "beta_feedback.json",
        beta_result.outcome_feedback.model_dump(mode="json") if beta_result.outcome_feedback else {"recorded": False},
    )

    # 3. Negative transfer checks.
    negative_cases: list[dict[str, Any]] = []
    # (a) Different engine
    diff_engine = beta_task.model_copy(update={"task_id": "neg_engine", "database_engine": DatabaseEngine.POSTGRESQL})
    pack_engine = container.memory.build_starter_pack("agent_beta", diff_engine)
    negative_cases.append({"case": "different_engine", "retrieved_count": len(pack_engine.lessons), "excluded": not pack_engine.lessons})
    # (b) Incompatible version
    diff_version = beta_task.model_copy(update={"task_id": "neg_version", "database_version": "3.20.0"})
    pack_version = container.memory.build_starter_pack("agent_beta", diff_version)
    negative_cases.append({"case": "incompatible_version", "retrieved_count": len(pack_version.lessons), "excluded": not pack_version.lessons})
    # (c) Incompatible workload
    diff_workload = beta_task.model_copy(update={"task_id": "neg_workload", "workload_profile": WorkloadProfile.WRITE_HEAVY})
    pack_workload = container.memory.build_starter_pack("agent_beta", diff_workload)
    negative_cases.append({"case": "incompatible_workload", "retrieved_count": len(pack_workload.lessons), "excluded": not pack_workload.lessons})
    # (d) Wrong fixture
    diff_fixture = beta_task.model_copy(update={"task_id": "neg_fixture", "fixture_id": "fixture_sqlite_write_v1"})
    pack_fixture = container.memory.build_starter_pack("agent_beta", diff_fixture)
    negative_cases.append({"case": "wrong_fixture", "retrieved_count": len(pack_fixture.lessons), "excluded": not pack_fixture.lessons})
    # (e) Wrong table context
    diff_table = beta_task.model_copy(update={"task_id": "neg_table", "table_ids": ["unrelated_table"]})
    pack_table = container.memory.build_starter_pack("agent_beta", diff_table)
    negative_cases.append({"case": "wrong_table_context", "retrieved_count": len(pack_table.lessons), "excluded": not pack_table.lessons})
    # (f) Incompatible fault type
    diff_fault = beta_task.model_copy(update={"task_id": "neg_fault", "fault_type": FaultType.LOCK_CONTENTION})
    pack_fault = container.memory.build_starter_pack("agent_beta", diff_fault)
    negative_cases.append({"case": "incompatible_fault_type", "retrieved_count": len(pack_fault.lessons), "excluded": not pack_fault.lessons})
    # (g) Unsupported / contradictory contribution rejected (QUARANTINED) and excluded from retrieval
    bad_task = _make_task("fixture_sqlite_orders_v1", "task_cold_transfer_bad")
    bad_draft = LessonDraft(
        title="False claim: index breaks result correctness",
        description="A deliberately incorrect claim asserting that creating an index changes query results.",
        fault_type=FaultType.SLOW_QUERY,
        scope=LessonScope(
            database_engine=DatabaseEngine.SQLITE,
            fault_type=FaultType.SLOW_QUERY,
            workload_profile=WorkloadProfile.READ_HEAVY,
            query_pattern="fixture query template query_template_orders_lookup",
            table_size_band=TableSizeBand.MEDIUM,
        ),
        action=CreateIndexAction(
            fixture_id="fixture_sqlite_orders_v1",
            database_engine=DatabaseEngine.SQLITE,
            table_id="orders",
            column_ids=["customer_id"],
            expected_effects=["Test negative correctness claim"],
        ),
        expected_effects=["Verify verifier rejects contradictory claim"],
        claims=[
            LessonClaim(
                claim_id="bad_correctness",
                statement="The action changes correct results in the registered fixture.",
                claim_type=ClaimType.CORRECTNESS,
                criticality=ClaimCriticality.CRITICAL,
                expected_observation="result incorrectness",
                required_evidence_types=[EvidenceType.SANDBOX_RUN],
            )
        ],
        provenance=Provenance(
            source_agent_id="agent_alpha",
            source_run_id="neg_bad_run",
            source_task_id=bad_task.task_id,
            source_type=SourceType.STRUCTURED_LESSON,
            source_reference="negative_transfer_test",
            prompt_version="neg-v1",
            provider="manual",
            model_id="manual",
            execution_trace_reference="neg_trace_001",
        ),
    )
    bad_result = container.mode_service.verify_lesson(
        Mode1Request(task_context=bad_task, lesson_draft=bad_draft, source_agent_id="agent_alpha", idempotency_key="cold_transfer_bad_001")
    )
    pack_after_bad = container.memory.build_starter_pack("agent_beta", beta_task)
    bad_lesson_id = bad_result.candidate.lesson_id if bad_result.candidate else None
    negative_cases.append(
        {
            "case": "contradictory_contribution_quarantined",
            "lifecycle_status": bad_result.lifecycle_status.value if bad_result.lifecycle_status else None,
            "excluded_from_starter_pack": all(
                item.lesson.lesson_id != bad_lesson_id for item in pack_after_bad.lessons
            ),
        }
    )
    _write_json(output_dir / "negative_cases.json", negative_cases)

    # 4. Restart persistence verification.
    memory2, verifier2 = _build_services(output_dir, settings)
    reloaded_lesson = memory2.lessons.get_lesson(alpha_lesson.lesson_id) if alpha_lesson else None
    reloaded_report = (
        verifier2.store.get_report(alpha_result.verification_report.verification_id)
        if alpha_result.verification_report
        else None
    )
    reloaded_evidence = (
        verifier2.store.list_evidence(alpha_result.verification_report.verification_id)
        if alpha_result.verification_report
        else []
    )
    restart_ok = bool(
        reloaded_lesson is not None
        and reloaded_lesson.lifecycle_status is LessonLifecycleStatus.VERIFIED
        and reloaded_report is not None
        and len(reloaded_evidence) > 0
        and _count_episodes(memory2, "agent_alpha") >= 1
        and _count_episodes(memory2, "agent_beta") >= 1
    )

    summary = {
        "provider_mode": provider_desc.mode.value,
        "provider_implementation": provider_desc.implementation,
        "alpha_status": alpha_result.status.value,
        "alpha_lifecycle": alpha_result.lifecycle_status.value if alpha_result.lifecycle_status else None,
        "beta_private_episodes_at_entry": 0,
        "beta_starter_pack_count": len(beta_pack.lessons),
        "beta_retrieved_exact_alpha_lesson": bool(
            alpha_lesson
            and any(
                item.lesson.lesson_id == alpha_lesson.lesson_id
                and item.lesson.version == alpha_lesson.version
                for item in beta_pack.lessons
            )
        ),
        "beta_memory_usage_status": beta_result.memory_usage.status.value if beta_result.memory_usage else None,
        "beta_applied_lesson_id": beta_result.applied_lesson.lesson_id if beta_result.applied_lesson else None,
        "beta_feedback_recorded": beta_result.outcome_feedback is not None,
        "negative_cases_all_passed": all(
            c.get("excluded", c.get("excluded_from_starter_pack", False)) for c in negative_cases
        ),
        "restart_persistence_verified": restart_ok,
        "note": (
            "Real persistent SQLite memory and real SQLite verification/sandbox were used. "
            f"Agent reasoning used {provider_desc.implementation} ({provider_desc.mode.value})."
        ),
    }
    _write_json(output_dir / "summary.json", summary)

    lines = [
        "# Cold-Start Alpha-to-Beta Transfer Experiment",
        "",
        f"- **Provider:** `{summary['provider_implementation']}` (`{summary['provider_mode']}`)",
        f"- **Memory & Verifier:** Real SQLite (`LiveMemoryAdapter` + `RealVerifier` / `Sandbox`)",
        f"- **SQLite version:** `{sqlite3.sqlite_version}`",
        f"- **Alpha outcome:** `{summary['alpha_status']}` / `{summary['alpha_lifecycle']}`",
        f"- **Beta private episodes at entry:** `{summary['beta_private_episodes_at_entry']}`",
        f"- **Beta retrieved exact Alpha lesson:** `{summary['beta_retrieved_exact_alpha_lesson']}`",
        f"- **Beta memory usage status:** `{summary['beta_memory_usage_status']}`",
        f"- **Beta feedback recorded:** `{summary['beta_feedback_recorded']}`",
        f"- **Negative cases all passed:** `{summary['negative_cases_all_passed']}`",
        f"- **Restart persistence verified:** `{summary['restart_persistence_verified']}`",
        "",
        "## Negative Cases",
        "",
        "| Case | Result |",
        "| --- | --- |",
    ]
    for case in negative_cases:
        passed = case.get("excluded", case.get("excluded_from_starter_pack", False))
        detail = case.get("lifecycle_status") or f"retrieved={case.get('retrieved_count')}"
        lines.append(f"| `{case['case']}` | {'PASS' if passed else 'FAIL'} ({detail}) |")
    (output_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/evaluation/live-cold-transfer"))
    parser.add_argument("--provider", choices=("fake", "openai_compatible"), default="fake")
    args = parser.parse_args()
    summary = run_experiment(args.output, llm_provider=args.provider)
    print(json.dumps(summary, indent=2))
    ok = (
        summary["alpha_lifecycle"] == "VERIFIED"
        and summary["beta_retrieved_exact_alpha_lesson"]
        and summary["beta_feedback_recorded"]
        and summary["negative_cases_all_passed"]
        and summary["restart_persistence_verified"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
