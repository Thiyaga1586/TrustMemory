#!/usr/bin/env python3
"""Four-part judge demonstration of Evidence-Bounded Collective Intelligence.

Part A - Learn:        Alpha solves create_index on read-heavy orders -> verified + ApplicabilityContract.
Part B - Transfer:     Cold Beta (0 episodes) presents compatible task -> DIRECT_TRANSFER; holdout -> PROBE_REQUIRED -> SQLite probe.
Part C - Reject:       Write-heavy near-miss task -> ABSTAIN (contraindication: workload_is_write_heavy).
Part D - Recover:      Invalidate source lesson -> derived child quarantined, holder views invalidated,
                       state/holder/decision recovery closure reported, zombie retrieval blocked.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
from pathlib import Path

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
    SourceType,
)
from backend.app.contracts.lessons import LessonClaim, LessonDraft, LessonScope
from backend.app.contracts.provenance import Provenance
from backend.app.contracts.tasks import TaskContext
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
from backend.app.transfer.applicability import build_applicability_contract
from backend.app.transfer.gate import CounterfactualTransferGate
from backend.app.transfer.lineage import LineageStore
from backend.app.verification.fixtures import QUERY_ID, get_fixture
from backend.app.verification.service import RealVerifier

POLICY = "verification-policy-2026.1"


def _task(fixture_id: str, task_id: str) -> TaskContext:
    f = get_fixture(fixture_id)
    return TaskContext(
        task_id=task_id,
        description=f"Optimize {f.fault.value} on {fixture_id} orders table.",
        fault_type=f.fault,
        database_engine=DatabaseEngine.SQLITE,
        database_version=sqlite3.sqlite_version,
        workload_profile=f.workload,
        fixture_id=fixture_id,
        query_template_id=QUERY_ID,
        table_ids=["orders"],
        row_count_band=f.row_count_band,
    )


def _draft(fixture_id: str, run_id: str, task_id: str, title: str) -> LessonDraft:
    f = get_fixture(fixture_id)
    return LessonDraft(
        title=title,
        description=f"Index orders(customer_id) for {f.workload.value} lookup on {fixture_id}.",
        fault_type=f.fault,
        scope=LessonScope(
            database_engine=DatabaseEngine.SQLITE,
            fault_type=f.fault,
            workload_profile=f.workload,
            query_pattern=QUERY_ID,
            table_size_band=f.row_count_band,
        ),
        action=CreateIndexAction(
            fixture_id=fixture_id,
            database_engine=DatabaseEngine.SQLITE,
            table_id="orders",
            column_ids=["customer_id"],
            expected_effects=["Reduce selective lookup latency"],
        ),
        expected_effects=["Improve selective lookup latency"],
        claims=[
            LessonClaim(
                claim_id="performance",
                statement="The action improves the measured objective in the registered fixture.",
                claim_type=ClaimType.PERFORMANCE,
                criticality=ClaimCriticality.CRITICAL,
                expected_observation="objective improves",
                required_evidence_types=[EvidenceType.SANDBOX_RUN],
            ),
            LessonClaim(
                claim_id="correctness",
                statement="The action preserves correct results in the registered fixture.",
                claim_type=ClaimType.CORRECTNESS,
                criticality=ClaimCriticality.CRITICAL,
                expected_observation="result correctness",
                required_evidence_types=[EvidenceType.SANDBOX_RUN],
            ),
        ],
        provenance=Provenance(
            source_agent_id="agent_alpha",
            source_run_id=run_id,
            source_task_id=task_id,
            source_type=SourceType.STRUCTURED_LESSON,
            source_reference="evidence_bounded_demo",
            prompt_version="demo-v1",
            provider="demo-runner",
            model_id="deterministic-demo",
            execution_trace_reference=run_id,
        ),
    )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="trustmemory-ebci-demo-") as tmp:
        root = Path(tmp)
        mem_svc = MemoryServices.from_database(
            MemoryDatabase(MemoryDatabaseSettings(path=root / "memory.sqlite3")),
            policy_version=POLICY,
            strict_eligibility=True,
        )
        memory = LiveMemoryAdapter(mem_svc)
        verifier = RealVerifier(policy_version=POLICY, evidence_path=root / "evidence.sqlite3")
        store = LineageStore(root / "transfer.sqlite3")
        gate = CounterfactualTransferGate(lineage_store=store)

        # Part A - Learn
        alpha_task = _task("fixture_sqlite_orders_v1", "demo_alpha_task")
        alpha_cand = memory.publish_candidate(
            _draft("fixture_sqlite_orders_v1", "demo_alpha_run", alpha_task.task_id, "Index orders(customer_id) read-heavy"),
            "demo_alpha_key",
        )
        alpha_rep = verifier.verify_lesson(alpha_cand, POLICY)
        alpha_lesson = memory.apply_verification_report(alpha_rep)
        contract = build_applicability_contract(alpha_lesson, alpha_rep, verifier.store.list_evidence(alpha_rep.verification_id))
        store.save_contract(contract)

        # Part B - Positive Transfer & Near-Boundary Probe
        beta_exact_task = _task("fixture_sqlite_orders_v1", "demo_beta_exact")
        t_exact, _ = gate.evaluate(lesson=alpha_lesson, contract=contract, task=beta_exact_task, receiving_agent_id="agent_beta", sandbox=verifier.action_executor)
        store.record_delivery(lesson_id=alpha_lesson.lesson_id, lesson_version=alpha_lesson.version, agent_id="agent_beta", pack_id="demo_pack_beta")

        beta_holdout_task = _task("fixture_sqlite_orders_holdout_v1", "demo_beta_holdout")
        t_probe, probe = gate.evaluate(lesson=alpha_lesson, contract=contract, task=beta_holdout_task, receiving_agent_id="agent_beta", sandbox=verifier.action_executor, run_probe=True)

        # Part C - Reject Tempting Write-Heavy Near-Miss
        write_task = _task("fixture_sqlite_write_v1", "demo_beta_write_nearmiss")
        t_reject, _ = gate.evaluate(lesson=alpha_lesson, contract=contract, task=write_task, receiving_agent_id="agent_beta", sandbox=verifier.action_executor)

        # Part D - Lineage-Complete Recovery
        derived_cand = memory.publish_candidate(
            _draft("fixture_sqlite_orders_v1", "demo_derived_run", "demo_derived_task", "Derived index heuristic"),
            "demo_derived_key",
        )
        derived_rep = verifier.verify_lesson(derived_cand, POLICY)
        derived_lesson = memory.apply_verification_report(derived_rep)
        store.record_derivation(
            parent_lesson_id=alpha_lesson.lesson_id,
            parent_version=alpha_lesson.version,
            child_lesson_id=derived_lesson.lesson_id,
            child_version=derived_lesson.version,
            reason="Derived from Alpha's read-heavy index lesson",
        )
        store.record_delivery(lesson_id=derived_lesson.lesson_id, lesson_version=derived_lesson.version, agent_id="agent_delta", pack_id="demo_pack_delta")
        store.record_decision(decision_id="demo_dec_delta_1", lesson_id=derived_lesson.lesson_id, lesson_version=derived_lesson.version, agent_id="agent_delta", task_id="demo_delta_task", outcome="APPLIED", external_effect_reversible=True)

        recovery = store.revoke_and_recover(
            source_lesson_id=alpha_lesson.lesson_id,
            source_version=alpha_lesson.version,
            reason="Controlled contradictory evidence invalidated source lesson",
            memory_services=mem_svc,
        )
        t_zombie, _ = gate.evaluate(
            lesson=memory.get_lesson(derived_lesson.lesson_id, derived_lesson.version),
            contract=contract,
            task=beta_exact_task,
            receiving_agent_id="agent_beta",
        )

        output = {
            "part_a_learn": {
                "lesson_id": alpha_lesson.lesson_id,
                "version": alpha_lesson.version,
                "lifecycle": alpha_lesson.lifecycle_status.value,
                "verification_id": alpha_rep.verification_id,
                "contraindications": contract.contraindications,
                "correctness_verified": contract.evidence.correctness_verified,
                "performance_improved": contract.evidence.performance_improved,
            },
            "part_b_transfer": {
                "exact_decision": t_exact.final_decision.value,
                "exact_matched": t_exact.matched_preconditions,
                "holdout_initial_decision": t_probe.initial_decision.value,
                "holdout_final_decision": t_probe.final_decision.value,
                "holdout_probe_id": probe.probe_id if probe else None,
                "holdout_probe_speedup": round(probe.speedup, 2) if (probe and probe.speedup) else None,
            },
            "part_c_reject_write_heavy": {
                "decision": t_reject.final_decision.value,
                "mismatched": t_reject.mismatched_preconditions,
                "rationale": t_reject.rationale,
            },
            "part_d_recovery": {
                "revocation_id": recovery.revocation_id,
                "withdrawn_count": len(recovery.withdrawn_lessons),
                "state_closure": recovery.state_closure,
                "holder_closure": recovery.holder_closure,
                "decision_closure": recovery.decision_closure,
                "derived_zombie_blocked": t_zombie.final_decision.value == "ABSTAIN",
            },
        }
        print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
