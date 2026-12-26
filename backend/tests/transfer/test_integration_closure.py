"""Closure regression tests for applicability, probe bounds, sidecar consistency,
concurrency, multi-level lineage recovery, and real HTTP transfer routing.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.contracts.actions import CreateIndexAction
from backend.app.contracts.enums import (
    ClaimCriticality,
    ClaimType,
    DatabaseEngine,
    EvidenceType,
    LessonLifecycleStatus,
    SourceType,
    ToolExecutionStatus,
)
from backend.app.contracts.lessons import LessonClaim, LessonDraft, LessonScope
from backend.app.contracts.provenance import Provenance
from backend.app.contracts.tasks import TaskContext
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.orchestration.dependency_container import build_container
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings, MemoryDatabaseBusyError
from backend.app.transfer import (
    CounterfactualTransferGate,
    LineageStore,
    TransferDecision,
    build_applicability_contract,
)
from backend.app.transfer.applicability import task_fingerprint
from backend.app.verification.fixtures import QUERY_ID, get_fixture
from backend.app.verification.service import RealVerifier

POLICY = "verification-policy-2026.1"


def _task(fixture_id: str = "fixture_sqlite_orders_v1", task_id: str = "t_1", **overrides) -> TaskContext:
    f = get_fixture(fixture_id)
    base = dict(
        task_id=task_id,
        description="Closure regression task.",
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


def _draft(fixture_id: str = "fixture_sqlite_orders_v1", run_id: str = "run_closure_1") -> LessonDraft:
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
            source_reference="closure-test",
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
    store = LineageStore(tmp_path / "memory.sqlite3.transfer.sqlite3")
    gate = CounterfactualTransferGate(lineage_store=store)
    return svc, mem, ver, store, gate


class _StubSandbox:
    def __init__(self, result: dict[str, Any]) -> None:
        self._result = result

    def experiment(self, action, *, fixture_id: str, task: TaskContext) -> dict[str, Any]:
        return self._result


def test_probe_binds_exact_context_and_never_widens_contract(tmp_path) -> None:
    _, mem, ver, store, gate = _setup(tmp_path)
    lesson = mem.apply_verification_report(
        ver.verify_lesson(mem.publish_candidate(_draft(), "k_scope_bind"), POLICY)
    )
    contract = build_applicability_contract(
        lesson, ver.store.get_report(lesson.verification_id), ver.store.list_evidence(lesson.verification_id)
    )
    store.save_contract(contract)
    before_json = store.get_contract(lesson.lesson_id, lesson.version).model_dump_json()

    holdout_task = _task("fixture_sqlite_orders_holdout_v1", "t_holdout_bind")
    trace, probe = gate.evaluate(
        lesson=lesson,
        contract=contract,
        task=holdout_task,
        receiving_agent_id="agent_beta",
        sandbox=ver.action_executor,
        run_probe=True,
    )
    assert probe is not None
    assert probe.lesson_id == lesson.lesson_id
    assert probe.lesson_version == lesson.version
    assert probe.task_fixture_id == holdout_task.fixture_id
    assert probe.receiving_task_fingerprint == task_fingerprint(holdout_task)
    assert probe.receiving_workload == holdout_task.workload_profile.value.lower()
    assert probe.receiving_engine_version == holdout_task.database_version
    assert trace.receiving_task_fingerprint == probe.receiving_task_fingerprint

    # Original contract must remain completely unchanged (never widened by a single holdout probe!).
    after_json = store.get_contract(lesson.lesson_id, lesson.version).model_dump_json()
    assert after_json == before_json

    # A write-heavy near-miss task must STILL abstain even after the holdout probe passed.
    wh_trace, wh_probe = gate.evaluate(
        lesson=lesson,
        contract=contract,
        task=_task("fixture_sqlite_write_v1", "t_wh"),
        receiving_agent_id="agent_beta",
        sandbox=ver.action_executor,
        run_probe=True,
    )
    assert wh_trace.final_decision is TransferDecision.ABSTAIN
    assert wh_probe is None
    assert "contraindication:workload_is_write_heavy" in wh_trace.mismatched_preconditions


def test_inconclusive_and_excess_write_overhead_probes_abstain_without_mutating_status(tmp_path) -> None:
    _, mem, ver, store, gate = _setup(tmp_path)
    lesson = mem.apply_verification_report(
        ver.verify_lesson(mem.publish_candidate(_draft(), "k_inconc"), POLICY)
    )
    contract = build_applicability_contract(
        lesson, ver.store.get_report(lesson.verification_id), ver.store.list_evidence(lesson.verification_id)
    )
    store.save_contract(contract)
    holdout_task = _task("fixture_sqlite_orders_holdout_v1", "t_holdout_inconc")

    # Even if a buggy sandbox reports improved=1 with performance_conclusive=0, gate MUST abstain.
    inconclusive_sandbox = _StubSandbox(
        {
            "status": ToolExecutionStatus.COMPLETED.value,
            "metrics": {"correct": 1, "improved": 1, "performance_conclusive": 0, "speedup": 1.8},
        }
    )
    trace_i, probe_i = gate.evaluate(
        lesson=lesson, contract=contract, task=holdout_task, receiving_agent_id="agent_beta", sandbox=inconclusive_sandbox
    )
    assert probe_i is not None
    assert probe_i.decision_after_probe is TransferDecision.ABSTAIN
    assert trace_i.final_decision is TransferDecision.ABSTAIN
    assert "inconclusive" in probe_i.rationale.lower()

    # Excessive write overhead on a read-heavy probe must abstain.
    high_overhead_sandbox = _StubSandbox(
        {
            "status": ToolExecutionStatus.COMPLETED.value,
            "metrics": {
                "correct": 1,
                "improved": 1,
                "performance_conclusive": 1,
                "speedup": 2.5,
                "write_overhead_ratio": 2.2,
            },
        }
    )
    trace_w, probe_w = gate.evaluate(
        lesson=lesson, contract=contract, task=holdout_task, receiving_agent_id="agent_beta", sandbox=high_overhead_sandbox
    )
    assert probe_w is not None
    assert probe_w.decision_after_probe is TransferDecision.ABSTAIN
    assert trace_w.final_decision is TransferDecision.ABSTAIN
    assert "write overhead" in probe_w.rationale.lower()

    # A failed probe on a CANDIDATE lesson must never promote it to VERIFIED.
    cand = mem.publish_candidate(_draft(run_id="run_cand_probe"), "k_cand_probe")
    cand_contract = contract.model_copy(update={"lesson_id": cand.lesson_id, "lesson_version": cand.version})
    t_cand, _ = gate.evaluate(
        lesson=cand, contract=cand_contract, task=holdout_task, receiving_agent_id="agent_beta", sandbox=high_overhead_sandbox
    )
    assert t_cand.final_decision is TransferDecision.ABSTAIN
    assert mem.get_lesson(cand.lesson_id, cand.version).lifecycle_status is LessonLifecycleStatus.CANDIDATE


def test_sidecar_failure_recovery_and_pending_sync_fail_closed(tmp_path) -> None:
    svc, mem, ver, store, gate = _setup(tmp_path)
    lesson = mem.apply_verification_report(
        ver.verify_lesson(mem.publish_candidate(_draft(run_id="run_sync"), "k_sync"), POLICY)
    )
    contract = build_applicability_contract(
        lesson, ver.store.get_report(lesson.verification_id), ver.store.list_evidence(lesson.verification_id)
    )
    store.save_contract(contract)
    delivery_id = store.record_delivery(
        lesson_id=lesson.lesson_id, lesson_version=lesson.version, agent_id="agent_beta", pack_id="pack_sync"
    )

    class _FailingLifecycle:
        def transition_status(self, *args, **kwargs):
            raise MemoryDatabaseBusyError("Simulated crash/busy during quarantine")

    class _FailingMemoryServices:
        lessons = svc.lessons
        lifecycle = _FailingLifecycle()

    # Member 2 update fails while sidecar tombstone succeeds -> PENDING_MEMORY_SYNC + fail closed!
    partial = store.revoke_and_recover(
        source_lesson_id=lesson.lesson_id,
        source_version=lesson.version,
        reason="Simulated partial failure during revocation",
        memory_services=_FailingMemoryServices(),
    )
    assert partial.recovery_state == "PENDING_MEMORY_SYNC"
    assert partial.state_closure == 0.0
    assert partial.holder_closure == 1.0
    assert store.is_delivery_invalidated(delivery_id) is True
    assert len(store.list_pending_sync()) == 1

    # Member 2 still says VERIFIED during the crash window, yet the gate MUST fail closed!
    assert mem.get_lesson(lesson.lesson_id, lesson.version).lifecycle_status is LessonLifecycleStatus.VERIFIED
    blocked_trace, _ = gate.evaluate(
        lesson=mem.get_lesson(lesson.lesson_id, lesson.version),
        contract=contract,
        task=_task(),
        receiving_agent_id="agent_beta",
    )
    assert blocked_trace.final_decision is TransferDecision.ABSTAIN
    assert "lesson_revoked" in blocked_trace.mismatched_preconditions

    # Reconciling later finishes the authoritative Member 2 transition and clears pending_memory_sync.
    reconciled = store.reconcile_pending_revocations(svc)
    assert len(reconciled) == 1 and reconciled[0]["applied"] is True
    assert store.list_pending_sync() == []
    assert mem.get_lesson(lesson.lesson_id, lesson.version).lifecycle_status is LessonLifecycleStatus.QUARANTINED

    # Sidecar-only call (no memory service) never overclaims state_closure=1.0.
    other = mem.apply_verification_report(
        ver.verify_lesson(mem.publish_candidate(_draft(run_id="run_sidecar_only"), "k_so"), POLICY)
    )
    so_report = store.revoke_and_recover(
        source_lesson_id=other.lesson_id,
        source_version=other.version,
        reason="Sidecar-only tombstone",
        memory_services=None,
    )
    assert so_report.recovery_state == "SIDECAR_ONLY"
    assert so_report.state_closure == 0.0


def test_multilevel_lineage_cycle_safe_and_idempotent_concurrent_revocation(tmp_path) -> None:
    svc, mem, ver, store, gate = _setup(tmp_path)
    g = mem.apply_verification_report(ver.verify_lesson(mem.publish_candidate(_draft(run_id="r_gp"), "k_gp"), POLICY))
    p = mem.apply_verification_report(ver.verify_lesson(mem.publish_candidate(_draft(run_id="r_pa"), "k_pa"), POLICY))
    c = mem.apply_verification_report(ver.verify_lesson(mem.publish_candidate(_draft(run_id="r_ch"), "k_ch"), POLICY))
    c_contract = build_applicability_contract(c, ver.store.get_report(c.verification_id), [])
    store.save_contract(c_contract)

    # 3-level chain + cycle back to grandparent (BFS must terminate cleanly).
    store.record_derivation(parent_lesson_id=g.lesson_id, parent_version=g.version, child_lesson_id=p.lesson_id, child_version=p.version)
    store.record_derivation(parent_lesson_id=p.lesson_id, parent_version=p.version, child_lesson_id=c.lesson_id, child_version=c.version)
    store.record_derivation(parent_lesson_id=c.lesson_id, parent_version=c.version, child_lesson_id=g.lesson_id, child_version=g.version)

    store.record_delivery(lesson_id=g.lesson_id, lesson_version=g.version, agent_id="agent_beta", pack_id="pk_g")
    store.record_delivery(lesson_id=c.lesson_id, lesson_version=c.version, agent_id="agent_delta", pack_id="pk_c")
    store.record_decision(
        decision_id="dec_c",
        lesson_id=c.lesson_id,
        lesson_version=c.version,
        agent_id="agent_delta",
        task_id="t_delta",
        outcome="APPLIED",
        external_effect_reversible=True,
    )

    # Run two concurrent revocations + one concurrent gate evaluation.
    def _revoke():
        return store.revoke_and_recover(
            source_lesson_id=g.lesson_id,
            source_version=g.version,
            reason="Root invalidated under concurrency",
            memory_services=svc,
        )

    def _eval():
        return gate.evaluate(lesson=mem.get_lesson(c.lesson_id, c.version), contract=c_contract, task=_task(), receiving_agent_id="agent_beta")

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        f1 = pool.submit(_revoke)
        f2 = pool.submit(_revoke)
        f3 = pool.submit(_eval)
        r1, r2, (ev_trace, _) = f1.result(), f2.result(), f3.result()

    assert r1.revocation_id == r2.revocation_id
    assert {r1.idempotent_replay, r2.idempotent_replay} == {False, True}
    assert r1.state_closure == 1.0 and r2.state_closure == 1.0
    assert r1.holder_closure == 1.0
    assert r1.decision_closure == 1.0
    assert len(r1.withdrawn_lessons) == 3
    for item in (g, p, c):
        assert mem.get_lesson(item.lesson_id, item.version).lifecycle_status is LessonLifecycleStatus.QUARANTINED
    assert ev_trace.final_decision in (TransferDecision.DIRECT_TRANSFER, TransferDecision.ABSTAIN)

    # After completion, grandchild is strictly blocked.
    after_trace, _ = gate.evaluate(
        lesson=mem.get_lesson(c.lesson_id, c.version), contract=c_contract, task=_task(), receiving_agent_id="agent_beta"
    )
    assert after_trace.final_decision is TransferDecision.ABSTAIN


def test_http_routing_auth_errors_and_sidecar_path_alignment(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "custom_injected_memory.sqlite3"
    ev_path = tmp_path / "custom_evidence.sqlite3"
    # Intentionally point MEMORY_DB_PATH elsewhere to verify router uses injected DB path!
    monkeypatch.setenv("MEMORY_DB_PATH", str(tmp_path / "wrong_default.sqlite3"))
    monkeypatch.setenv("VERIFICATION_EVIDENCE_PATH", str(ev_path))
    agent_token = "agent-secret-token-with-at-least-32-chars-0001"
    verifier_token = "verifier-secret-token-with-at-least-32-chars-0002"
    keys = [
        {
            "principal": "agent_beta",
            "roles": ["agent"],
            "agent_id": "agent_beta",
            "token_sha256": hashlib.sha256(agent_token.encode()).hexdigest(),
        },
        {
            "principal": "verifier_m3",
            "roles": ["verifier"],
            "token_sha256": hashlib.sha256(verifier_token.encode()).hexdigest(),
        },
    ]
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "required")
    monkeypatch.setenv("MEMORY_API_KEYS", json.dumps(keys))

    svc = MemoryServices.from_database(
        MemoryDatabase(MemoryDatabaseSettings(path=db_path)),
        policy_version=POLICY,
        strict_eligibility=True,
    )
    mem = LiveMemoryAdapter(svc)
    ver = RealVerifier(policy_version=POLICY, evidence_path=ev_path)
    settings = Settings.from_env({"APP_ENV": "test", "DEPENDENCY_MODE": "live", "LLM_PROVIDER": "fake"})
    container = build_container(settings, memory=mem, verifier=ver)
    app = create_app(settings, container=container, configure_logs=False)
    client = TestClient(app)
    agent_headers = {"Authorization": f"Bearer {agent_token}"}
    verifier_headers = {"Authorization": f"Bearer {verifier_token}"}

    parent = mem.apply_verification_report(ver.verify_lesson(mem.publish_candidate(_draft(run_id="h_p"), "k_hp"), POLICY))
    child = mem.apply_verification_report(ver.verify_lesson(mem.publish_candidate(_draft(run_id="h_c"), "k_hc"), POLICY))

    # 1. Missing auth -> 401; secret never leaked.
    unauth = client.get("/api/v1/transfer/decisions")
    assert unauth.status_code == 401
    assert agent_token not in unauth.text and verifier_token not in unauth.text

    # 2. Missing lesson -> 404 (not 500!).
    missing = client.post(
        "/api/v1/transfer/evaluate",
        headers=agent_headers,
        json={"lesson_id": "lesson_does_not_exist", "task": _task().model_dump(mode="json")},
    )
    assert missing.status_code == 404

    # 3. Direct transfer, holdout probe, write-heavy abstention.
    direct = client.post(
        "/api/v1/transfer/evaluate",
        headers=agent_headers,
        json={"lesson_id": parent.lesson_id, "task": _task().model_dump(mode="json")},
    )
    assert direct.status_code == 200
    assert direct.json()["trace"]["final_decision"] == "DIRECT_TRANSFER"

    # Verify sidecar landed next to the injected DB, NOT wrong_default.sqlite3!
    assert (tmp_path / "custom_injected_memory.sqlite3.transfer.sqlite3").exists()
    assert not (tmp_path / "wrong_default.sqlite3.transfer.sqlite3").exists()

    probe_resp = client.post(
        "/api/v1/transfer/evaluate",
        headers=agent_headers,
        json={"lesson_id": parent.lesson_id, "task": _task("fixture_sqlite_orders_holdout_v1", "t_hp").model_dump(mode="json"), "run_probe": False},
    )
    assert probe_resp.status_code == 200
    assert probe_resp.json()["trace"]["initial_decision"] == "PROBE_REQUIRED"
    assert probe_resp.json()["trace"]["final_decision"] == "PROBE_REQUIRED"

    wh_resp = client.post(
        "/api/v1/transfer/evaluate",
        headers=agent_headers,
        json={"lesson_id": parent.lesson_id, "task": _task("fixture_sqlite_write_v1", "t_hwh").model_dump(mode="json")},
    )
    assert wh_resp.status_code == 200
    assert wh_resp.json()["trace"]["final_decision"] == "ABSTAIN"

    # 4. Agent role cannot revoke -> 403.
    forbid = client.post(
        "/api/v1/transfer/revoke",
        headers=agent_headers,
        json={"lesson_id": parent.lesson_id, "lesson_version": parent.version, "reason": "Unauthorized revoke attempt"},
    )
    assert forbid.status_code == 403

    # 5. Record derivation, revoke as verifier, replay idempotently, and verify descendant blocked.
    app.state.lineage_store.record_derivation(
        parent_lesson_id=parent.lesson_id, parent_version=parent.version, child_lesson_id=child.lesson_id, child_version=child.version
    )
    rev1 = client.post(
        "/api/v1/transfer/revoke",
        headers=verifier_headers,
        json={"lesson_id": parent.lesson_id, "lesson_version": parent.version, "reason": "HTTP revocation test"},
    )
    assert rev1.status_code == 200
    assert rev1.json()["recovery_state"] == "COMPLETE"
    assert rev1.json()["state_closure"] == 1.0
    assert rev1.json()["idempotent_replay"] is False

    rev2 = client.post(
        "/api/v1/transfer/revoke",
        headers=verifier_headers,
        json={"lesson_id": parent.lesson_id, "lesson_version": parent.version, "reason": "HTTP revocation test"},
    )
    assert rev2.status_code == 200
    assert rev2.json()["idempotent_replay"] is True
    assert rev2.json()["revocation_id"] == rev1.json()["revocation_id"]

    blocked = client.post(
        "/api/v1/transfer/evaluate",
        headers=agent_headers,
        json={"lesson_id": child.lesson_id, "task": _task().model_dump(mode="json")},
    )
    assert blocked.status_code == 200
    assert blocked.json()["trace"]["final_decision"] == "ABSTAIN"
    assert "lesson_revoked" in blocked.json()["trace"]["mismatched_preconditions"]

    # 6. Invalid request body -> 422 without leaking raw secrets.
    bad = client.post("/api/v1/transfer/revoke", headers=verifier_headers, json={"lesson_id": parent.lesson_id, "lesson_version": 0, "reason": "x"})
    assert bad.status_code == 422
    assert verifier_token not in bad.text
    assert client.get("/api/v1/transfer/contracts/nonexistent_lesson", headers=agent_headers).status_code == 404
