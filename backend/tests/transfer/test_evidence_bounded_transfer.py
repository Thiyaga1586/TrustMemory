"""Focused tests for Verified Applicability Contracts, Counterfactual Transfer Gate,
Lineage-Complete Recovery, and Independence-Aware Evidence.
"""

from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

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
    WorkloadProfile,
)
from backend.app.contracts.lessons import LessonClaim, LessonDraft, LessonScope
from backend.app.contracts.provenance import Provenance
from backend.app.contracts.tasks import TaskContext
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
from backend.app.transfer import (
    CounterfactualTransferGate,
    LineageStore,
    TransferDecision,
    assess_evidence_independence,
    build_applicability_contract,
    evaluate_applicability,
)
from backend.app.verification.fixtures import QUERY_ID, get_fixture
from backend.app.verification.service import RealVerifier
from backend.tests.transfer._helpers import make_verified_lesson

POLICY = "verification-policy-2026.1"


def _task(fixture_id: str = "fixture_sqlite_orders_v1", task_id: str = "t_1", **overrides) -> TaskContext:
    f = get_fixture(fixture_id)
    base = dict(
        task_id=task_id,
        description="Test task.",
        fault_type=f.fault,
        database_engine=DatabaseEngine.SQLITE,
        database_version=sqlite3.sqlite_version,
        workload_profile=f.workload,
        fixture_id=fixture_id,
        query_template_id=QUERY_ID,
        table_ids=["orders"],
        row_count_band=f.row_count_band,
    )
    base.update(overrides)
    return TaskContext(**base)


def _draft(fixture_id: str = "fixture_sqlite_orders_v1", run_id: str = "r_1") -> LessonDraft:
    f = get_fixture(fixture_id)
    return LessonDraft(
        title="Read-heavy index on orders(customer_id)",
        description="Improves selective lookup latency on read-heavy orders fixture.",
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
            expected_effects=["Reduce lookup latency"],
        ),
        expected_effects=["Reduce lookup latency"],
        claims=[
            LessonClaim(
                claim_id="perf",
                statement="The action improves the measured objective in the registered fixture.",
                claim_type=ClaimType.PERFORMANCE,
                criticality=ClaimCriticality.CRITICAL,
                expected_observation="objective improves",
                required_evidence_types=[EvidenceType.SANDBOX_RUN],
            ),
            LessonClaim(
                claim_id="corr",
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
            source_task_id="t_src",
            source_type=SourceType.STRUCTURED_LESSON,
            source_reference="test",
            prompt_version="test-v1",
            provider="test",
            model_id="test-model",
            execution_trace_reference=run_id,
        ),
    )


def _setup(tmp_path):
    svc = MemoryServices.from_database(
        MemoryDatabase(MemoryDatabaseSettings(path=tmp_path / "memory.sqlite3")),
        policy_version=POLICY,
        strict_eligibility=True,
    )
    mem = LiveMemoryAdapter(svc)
    ver = RealVerifier(policy_version=POLICY, evidence_path=tmp_path / "evidence.sqlite3")
    store = LineageStore(tmp_path / "transfer.sqlite3")
    gate = CounterfactualTransferGate(lineage_store=store)
    return svc, mem, ver, store, gate


def test_missing_contract_and_unknown_fields_never_wildcard(tmp_path) -> None:
    _, mem, _, _, _ = _setup(tmp_path)
    lesson, rep, ev_rows = make_verified_lesson(mem, _draft(), "k_missing")

    # Missing contract -> ABSTAIN (not treated as universally applicable).
    dec, _, _, unknown, _ = evaluate_applicability(None, _task(), lifecycle_status=lesson.lifecycle_status)
    assert dec is TransferDecision.ABSTAIN
    assert "applicability_contract=missing" in unknown

    # Contract with unknown workload -> PROBE_REQUIRED when probing allowed, ABSTAIN when disabled.
    contract = build_applicability_contract(lesson, rep, ev_rows)
    unknown_scope = contract.validated_scope.model_copy(update={"workload_type": "unknown"})
    unknown_contract = contract.model_copy(update={"validated_scope": unknown_scope})

    dec_probe, _, _, unk2, _ = evaluate_applicability(
        unknown_contract, _task(), lifecycle_status=lesson.lifecycle_status, probe_eligible=True
    )
    assert dec_probe is TransferDecision.PROBE_REQUIRED
    assert "workload_type=unknown" in unk2

    dec_noprobes, _, _, _, _ = evaluate_applicability(
        unknown_contract, _task(), lifecycle_status=lesson.lifecycle_status, probe_eligible=False
    )
    assert dec_noprobes is TransferDecision.ABSTAIN


def test_mismatched_engine_workload_and_table_are_rejected(tmp_path) -> None:
    _, mem, _, _, _ = _setup(tmp_path)
    lesson, rep, ev_rows = make_verified_lesson(mem, _draft(), "k_mismatch")
    contract = build_applicability_contract(lesson, rep, ev_rows)

    d_eng, _, mis_eng, _, _ = evaluate_applicability(
        contract, _task(database_engine=DatabaseEngine.POSTGRESQL), lifecycle_status=lesson.lifecycle_status
    )
    assert d_eng is TransferDecision.ABSTAIN and any("engine:" in m for m in mis_eng)

    d_wl, _, mis_wl, _, _ = evaluate_applicability(
        contract, _task("fixture_sqlite_write_v1"), lifecycle_status=lesson.lifecycle_status
    )
    assert d_wl is TransferDecision.ABSTAIN
    assert any("workload_type:" in m for m in mis_wl)
    assert "contraindication:workload_is_write_heavy" in mis_wl

    d_tbl, _, mis_tbl, _, _ = evaluate_applicability(
        contract, _task(table_ids=["other_table"]), lifecycle_status=lesson.lifecycle_status
    )
    assert d_tbl is TransferDecision.ABSTAIN and any("table:" in m for m in mis_tbl)


def test_correctness_only_contract_rejected_for_performance_transfer(tmp_path) -> None:
    _, mem, _, _, _ = _setup(tmp_path)
    lesson, rep, ev_rows = make_verified_lesson(mem, _draft(), "k_corr_only", performance_improved=False)
    contract = build_applicability_contract(lesson, rep, ev_rows)
    no_perf = contract.model_copy(
        update={"evidence": contract.evidence.model_copy(update={"performance_improved": False})}
    )
    dec, _, mis, _, _ = evaluate_applicability(
        no_perf, _task(), lifecycle_status=lesson.lifecycle_status, require_performance_claim=True
    )
    assert dec is TransferDecision.ABSTAIN
    assert "performance_claim_not_verified" in mis


def test_near_boundary_probe_executes_isolated_sandbox_and_persists_trace(tmp_path) -> None:
    _, mem, ver, store, gate = _setup(tmp_path)
    lesson, rep, ev_rows = make_verified_lesson(mem, _draft("fixture_sqlite_orders_v1"), "k_probe")
    contract = build_applicability_contract(lesson, rep, ev_rows)
    store.save_contract(contract)

    # Without probing -> stays PROBE_REQUIRED (never directly applied blindly!).
    holdout_task = _task("fixture_sqlite_orders_holdout_v1", "t_holdout")
    trace_no_probe, probe_none = gate.evaluate(
        lesson=lesson, contract=contract, task=holdout_task, receiving_agent_id="agent_beta", run_probe=False
    )
    assert trace_no_probe.initial_decision is TransferDecision.PROBE_REQUIRED
    assert trace_no_probe.final_decision is TransferDecision.PROBE_REQUIRED
    assert probe_none is None

    # With probing -> executes isolated disposable SQLite experiment and logs evidence.
    trace, probe = gate.evaluate(
        lesson=lesson,
        contract=contract,
        task=holdout_task,
        receiving_agent_id="agent_beta",
        sandbox=ver.action_executor,
        run_probe=True,
    )
    assert trace.initial_decision is TransferDecision.PROBE_REQUIRED
    assert probe is not None
    assert probe.correct is True
    assert trace.probe_id == probe.probe_id
    assert trace.final_decision in (TransferDecision.DIRECT_TRANSFER, TransferDecision.ABSTAIN)
    assert store.list_decision_traces(limit=5)


def test_lineage_complete_recovery_blocks_derived_zombie_and_measures_closure(tmp_path) -> None:
    svc, mem, _, store, gate = _setup(tmp_path)
    parent, _, _ = make_verified_lesson(mem, _draft(run_id="r_p"), "k_p")
    child, rep_c, ev_c = make_verified_lesson(mem, _draft(run_id="r_c"), "k_c")
    contract = build_applicability_contract(child, rep_c, ev_c)
    store.save_contract(contract)

    store.record_derivation(
        parent_lesson_id=parent.lesson_id,
        parent_version=parent.version,
        child_lesson_id=child.lesson_id,
        child_version=child.version,
        reason="Derived from parent",
    )
    store.record_delivery(lesson_id=parent.lesson_id, lesson_version=parent.version, agent_id="agent_beta", pack_id="p1")
    store.record_delivery(lesson_id=child.lesson_id, lesson_version=child.version, agent_id="agent_delta", pack_id="p2")
    store.record_decision(
        decision_id="dec_rev",
        lesson_id=parent.lesson_id,
        lesson_version=parent.version,
        agent_id="agent_beta",
        task_id="t_beta",
        outcome="APPLIED",
        external_effect_reversible=True,
    )
    store.record_decision(
        decision_id="dec_irrev",
        lesson_id=child.lesson_id,
        lesson_version=child.version,
        agent_id="agent_delta",
        task_id="t_delta",
        outcome="APPLIED",
        external_effect_reversible=False,
    )

    closure = store.revoke_and_recover(
        source_lesson_id=parent.lesson_id,
        source_version=parent.version,
        reason="Source invalidated by new contradictory evidence",
        memory_services=svc,
    )
    assert len(closure.withdrawn_lessons) == 2
    assert closure.state_closure == 1.0
    assert closure.holder_closure == 1.0
    # One reversible (closed) + one irreversible (honestly reported outstanding) -> 0.5!
    assert closure.decision_closure == 0.5
    assert len(closure.unresolved_external_effects) == 1
    assert mem.get_lesson(child.lesson_id, child.version).lifecycle_status is LessonLifecycleStatus.QUARANTINED

    # Derived child can never be retrieved or transferred again (no zombie memory!).
    trace, _ = gate.evaluate(
        lesson=mem.get_lesson(child.lesson_id, child.version),
        contract=contract,
        task=_task(),
        receiving_agent_id="agent_beta",
    )
    assert trace.final_decision is TransferDecision.ABSTAIN
    assert "lesson_revoked" in trace.mismatched_preconditions


def test_echo_amplification_never_counts_as_independent_corroboration() -> None:
    copied = [
        {"agent_id": "agent_alpha", "lineage_root": "run_1", "evidence_type": "LLM_OPINION"},
        {"agent_id": "agent_beta", "lineage_root": "run_1", "evidence_type": "COPIED_CLAIM", "copied_from": "agent_alpha"},
        {"agent_id": "agent_gamma", "lineage_root": "run_1", "evidence_type": "COPIED_CLAIM", "copied_from": "agent_beta"},
    ]
    res = assess_evidence_independence("claim_x", copied)
    assert res.is_independently_corroborated is False
    assert res.unique_source_lineages == 1
    assert res.copied_or_echo_reports == 2

    independent = [
        {"agent_id": "agent_alpha", "lineage_root": "run_a", "evidence_id": "ev_1", "evidence_type": "SANDBOX_RUN", "is_simulated": False},
        {"agent_id": "agent_beta", "lineage_root": "run_b", "evidence_id": "ev_2", "evidence_type": "SANDBOX_RUN", "is_simulated": False},
    ]
    res2 = assess_evidence_independence("claim_x", independent)
    assert res2.is_independently_corroborated is True
    assert res2.unique_source_lineages == 2
    assert res2.independent_sandbox_runs == 2


def test_transfer_api_endpoints_end_to_end(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "memory.sqlite3"))
    monkeypatch.setenv("VERIFICATION_EVIDENCE_PATH", str(tmp_path / "evidence.sqlite3"))
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "disabled")
    app = create_app(
        Settings.from_env({"APP_ENV": "test", "DEPENDENCY_MODE": "live", "LLM_PROVIDER": "fake"}),
        configure_logs=False,
    )
    client = TestClient(app)
    mem = app.state.container.memory
    lesson, rep, ev_rows = make_verified_lesson(mem, _draft(), "k_api")
    app.state.lineage_store = LineageStore(tmp_path / "memory.sqlite3.transfer.sqlite3")
    app.state.lineage_store.save_contract(build_applicability_contract(lesson, rep, ev_rows))
    eval_resp = client.post(
        "/api/v1/transfer/evaluate",
        json={"lesson_id": lesson.lesson_id, "receiving_agent_id": "agent_beta", "task": _task().model_dump(mode="json")},
    )
    assert eval_resp.status_code == 200, eval_resp.text
    assert eval_resp.json()["trace"]["final_decision"] == "DIRECT_TRANSFER"
    assert client.get(f"/api/v1/transfer/contracts/{lesson.lesson_id}").status_code == 200
    assert client.get("/api/v1/transfer/decisions").status_code == 200
    rev_resp = client.post(
        "/api/v1/transfer/revoke",
        json={"lesson_id": lesson.lesson_id, "lesson_version": lesson.version, "reason": "API revocation test"},
    )
    assert rev_resp.status_code == 200, rev_resp.text
    assert rev_resp.json()["state_closure"] == 1.0


def test_improved_metric_without_supported_performance_claim_cannot_authorize(tmp_path):
    _, mem, _, _, _ = _setup(tmp_path)
    lesson, report, evidence = make_verified_lesson(mem, _draft(), 'metric_only')
    contract = build_applicability_contract(lesson, report, evidence).model_copy(update={
        'supported_claims':['correctness:CORRECTNESS'],
    })
    assert contract.evidence.performance_improved
    decision, _, mismatched, _, _ = evaluate_applicability(
        contract, _task(), lifecycle_status=lesson.lifecycle_status, require_performance_claim=True)
    assert decision is TransferDecision.ABSTAIN
    assert 'performance_claim_not_verified' in mismatched


def test_probe_api_returns_measurements_without_reusable_payload(tmp_path, monkeypatch):
    from backend.app.transfer.contracts import CounterfactualProbeResult
    monkeypatch.setenv('MEMORY_DB_PATH', str(tmp_path / 'memory.sqlite3'))
    monkeypatch.setenv('VERIFICATION_EVIDENCE_PATH', str(tmp_path / 'evidence.sqlite3'))
    monkeypatch.setenv('MEMORY_API_AUTH_MODE', 'disabled')
    app = create_app(Settings.from_env({'APP_ENV':'test','DEPENDENCY_MODE':'live','LLM_PROVIDER':'fake'}), configure_logs=False)
    probe = CounterfactualProbeResult(probe_id='probe_test',lesson_id='lesson_test',lesson_version=1,
        task_fixture_id='fixture_test',action_type='create_index',write_overhead_ratio=1.7,
        write_overhead_budget=1.5,evidence_payload={'action':'withheld instructions'})
    app.state.lineage_store.save_probe(probe)
    with TestClient(app) as client:
        response=client.get('/api/v1/transfer/probes/probe_test')
        assert response.status_code==200
        assert response.json()['write_overhead_budget']==1.5
        assert 'evidence_payload' not in response.json()
        assert client.get('/api/v1/transfer/probes/probe_missing').status_code==404
