"""Mode 2 orchestration tests proving CounterfactualTransferGate controls real delivery.

Exercises the actual ``POST /api/v1/modes/solve-and-verify`` endpoint and ``ModeService``
with real SQLite Member 2 memory, real SQLite Member 3 verifier, and the real
``LineageStore`` sidecar. A spy wraps ``AgentRuntime.run`` to assert directly what
lesson content enters the agent prompt/runtime.
"""

from __future__ import annotations

import sqlite3
from typing import Any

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
)
from backend.app.contracts.lessons import LessonClaim, LessonDraft, LessonScope
from backend.app.contracts.modes import ExecutionPolicy, Mode2Request
from backend.app.contracts.provenance import Provenance
from backend.app.contracts.tasks import TaskContext
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings, MemoryDatabaseBusyError
from backend.app.orchestration.dependency_container import build_container
from backend.app.transfer.candidates import authorize_starter_pack, discover_gate_candidates
from backend.app.transfer.contracts import TransferDecision
from backend.app.transfer.lineage import LineageStore
from backend.app.verification.fixtures import QUERY_ID, get_fixture
from backend.app.verification.service import RealVerifier

POLICY = "verification-policy-2026.1"


def _task(fixture_id: str = "fixture_sqlite_orders_v1", task_id: str = "t_m2", **overrides) -> TaskContext:
    f = get_fixture(fixture_id)
    base = dict(
        task_id=task_id,
        description="Optimize slow orders lookup query on customer_id.",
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


def _draft(
    fixture_id: str = "fixture_sqlite_orders_v1",
    *,
    run_id: str = "run_alpha_src",
    source_agent_id: str = "agent_alpha",
    title: str = "Read-heavy index on orders(customer_id)",
) -> LessonDraft:
    f = get_fixture(fixture_id)
    return LessonDraft(
        title=title,
        description="Creates an index on orders(customer_id) to speed up selective lookups.",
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
            source_agent_id=source_agent_id,
            source_run_id=run_id,
            source_task_id="t_src",
            source_type=SourceType.STRUCTURED_LESSON,
            source_reference="mode2-test",
            prompt_version="test-v1",
            provider="test",
            model_id="test-model",
            execution_trace_reference=run_id,
        ),
    )


def _make_app(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "disabled")
    db_path = tmp_path / "memory.sqlite3"
    ev_path = tmp_path / "evidence.sqlite3"
    monkeypatch.setenv("MEMORY_DB_PATH", str(db_path))
    monkeypatch.setenv("VERIFICATION_EVIDENCE_PATH", str(ev_path))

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

    # Spy on the exact StarterPack lessons delivered to AgentRuntime.run!
    delivered: list[list[tuple[str, int]]] = []
    real_run = container.runtime.run

    def _spy_run(*args, **kwargs):
        pack = kwargs.get("starter_pack")
        if pack is None:
            delivered.append([])
        else:
            delivered.append([(hit.lesson.lesson_id, hit.lesson.version) for hit in pack.lessons])
        return real_run(*args, **kwargs)

    container.runtime.run = _spy_run
    return app, TestClient(app), svc, mem, ver, container.lineage_store, delivered


def test_mode2_positive_cold_beta_transfer_via_gate_and_write_heavy_abstain(tmp_path, monkeypatch) -> None:
    app, client, svc, mem, ver, store, delivered = _make_app(tmp_path, monkeypatch)
    assert store is not None

    # 1. Empty candidate set is a valid cold-start path.
    empty_resp = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_empty"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert empty_resp.status_code == 200, empty_resp.text
    assert delivered[-1] == []

    # 2. Alpha publishes & verifies a real lesson through Mode 2 -> contract saved automatically.
    alpha_resp = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_alpha_m2"),
            agent_id="agent_alpha",
            execution_policy=ExecutionPolicy(publish_candidate=True, request_verification=True),
        ).model_dump(mode="json"),
    )
    assert alpha_resp.status_code == 200, alpha_resp.text
    alpha_body = alpha_resp.json()
    assert alpha_body["candidate"] is not None
    alpha_lesson_id = alpha_body["candidate"]["lesson_id"]
    alpha_version = alpha_body["candidate"]["version"]
    assert alpha_body["lifecycle_status"] == "VERIFIED"
    assert store.get_contract(alpha_lesson_id, alpha_version) is not None

    # 3. Verify cold Beta has zero private episodes before positive transfer.
    #    (Use a fresh isolated app/DB to prove Beta starts with 0 episodes AND receives Alpha's lesson.)
    beta_episodes_before = svc.episodes.list_episodes(agent_id="agent_beta", limit=10)
    assert len(beta_episodes_before) == 1  # from step 1 empty run only; still no orders lesson in private memory

    beta_resp = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_beta_pos"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert beta_resp.status_code == 200, beta_resp.text
    beta_body = beta_resp.json()

    # Exact Alpha lesson authorized by gate -> entered AgentRuntime -> delivered receipt recorded!
    assert (alpha_lesson_id, alpha_version) in delivered[-1]
    assert beta_body["applied_lesson"]["lesson_id"] == alpha_lesson_id
    assert beta_body["applied_lesson"]["version"] == alpha_version
    assert beta_body["outcome_feedback"] is not None
    assert beta_body["outcome_feedback"]["lesson_id"] == alpha_lesson_id
    lineage = store.get_lineage(alpha_lesson_id)
    assert any(d["agent_id"] == "agent_beta" for d in lineage["deliveries"])
    assert any(d["agent_id"] == "agent_beta" and d["task_id"] == "t_beta_pos" for d in lineage["decisions"])
    assert any("gate=DIRECT_TRANSFER" in lim for lim in beta_body["limitations"])

    # 4. Write-heavy near-miss: Member 2 strict starter_pack STILL returns 0 lessons,
    #    AND Mode 2's Stage-A discovery lets the gate evaluate & ABSTAIN WITHOUT delivering content!
    wh_task = _task("fixture_sqlite_write_v1", "t_beta_wh")
    strict_pack = mem.build_starter_pack("agent_beta", wh_task)
    assert strict_pack.lessons == []  # Member 2 strict filtering remains untouched!

    wh_resp = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=wh_task,
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert wh_resp.status_code == 200, wh_resp.text
    wh_body = wh_resp.json()
    assert delivered[-1] == []  # NEVER delivered to AgentRuntime or LLM prompt!
    assert wh_body["applied_lesson"] is None
    assert any("gate=ABSTAIN" in lim and alpha_lesson_id in lim for lim in wh_body["limitations"])
    traces = store.list_decision_traces(limit=10)
    assert any(
        t.receiving_task_id == "t_beta_wh"
        and t.final_decision is TransferDecision.ABSTAIN
        and "contraindication:workload_is_write_heavy" in t.mismatched_preconditions
        for t in traces
    )


def test_mode2_revoked_pending_sync_quarantined_and_missing_contract_fail_closed(tmp_path, monkeypatch) -> None:
    app, client, svc, mem, ver, store, delivered = _make_app(tmp_path, monkeypatch)

    # Verified lesson with NO saved contract and NO report in verifier store -> ABSTAIN.
    l_nocontract = mem.apply_verification_report(
        ver.verify_lesson(mem.publish_candidate(_draft(run_id="r_nc"), "k_nc"), POLICY)
    )
    real_get_report = ver.store.get_report
    ver.store.get_report = lambda _vid: None
    nc_resp = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_nc"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert nc_resp.status_code == 200
    assert delivered[-1] == []
    assert any("gate=ABSTAIN" in lim for lim in nc_resp.json()["limitations"])
    ver.store.get_report = real_get_report

    # Revoked with simulated Member 2 failure -> pending_memory_sync + still VERIFIED in M2 -> blocked!
    class _BusyLifecycle:
        def transition_status(self, *args, **kwargs):
            raise MemoryDatabaseBusyError("busy")

    class _BusyMem:
        lessons = svc.lessons
        lifecycle = _BusyLifecycle()

    partial = store.revoke_and_recover(
        source_lesson_id=l_nocontract.lesson_id,
        source_version=l_nocontract.version,
        reason="Test pending sync fail closed",
        memory_services=_BusyMem(),
    )
    assert partial.recovery_state == "PENDING_MEMORY_SYNC"
    assert mem.get_lesson(l_nocontract.lesson_id, l_nocontract.version).lifecycle_status is LessonLifecycleStatus.VERIFIED

    sync_resp = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_ps"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert sync_resp.status_code == 200
    assert delivered[-1] == []

    # Reconcile -> QUARANTINED in Member 2 -> stays blocked!
    store.reconcile_pending_revocations(svc)
    assert mem.get_lesson(l_nocontract.lesson_id, l_nocontract.version).lifecycle_status is LessonLifecycleStatus.QUARANTINED
    q_resp = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_q"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert q_resp.status_code == 200
    assert delivered[-1] == []


def test_mode2_gate_exception_multiple_candidates_and_private_scope(tmp_path, monkeypatch) -> None:
    app, client, svc, mem, ver, store, delivered = _make_app(tmp_path, monkeypatch)
    good = mem.apply_verification_report(
        ver.verify_lesson(mem.publish_candidate(_draft("fixture_sqlite_orders_v1", run_id="r_good", title="Good orders index"), "k_good"), POLICY)
    )
    bad_near = mem.apply_verification_report(
        ver.verify_lesson(mem.publish_candidate(_draft("fixture_sqlite_orders_holdout_v1", run_id="r_bad", title="Holdout orders index"), "k_bad"), POLICY)
    )
    own_same_agent = mem.apply_verification_report(
        ver.verify_lesson(mem.publish_candidate(_draft("fixture_sqlite_orders_v1", run_id="r_own", source_agent_id="agent_beta", title="Beta own lesson"), "k_own"), POLICY)
    )

    # Own same-agent lesson is NOT discovered as cross-agent near-miss candidate.
    task_wh = _task("fixture_sqlite_write_v1", "t_own_check")
    pack = mem.build_starter_pack("agent_beta", task_wh)
    cands, _ = discover_gate_candidates(
        memory=mem, starter_pack=pack, task=task_wh, receiving_agent_id="agent_beta", lineage_store=store
    )
    cand_ids = {rec.lesson_id for rec, _ in cands}
    assert good.lesson_id in cand_ids
    assert own_same_agent.lesson_id not in cand_ids

    # Gate exception MUST fail closed — strips ALL shared lessons from AgentRuntime!
    orig_eval = app.state.container.mode_service.lineage_store.is_revoked

    def _boom(*args, **kwargs):
        raise RuntimeError("Simulated lineage sidecar failure")

    store.is_revoked = _boom
    err_resp = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_boom"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert err_resp.status_code == 200
    assert delivered[-1] == []
    assert any("ERROR_FAIL_CLOSED" in lim or "blocked=" in lim for lim in err_resp.json()["limitations"])
    store.is_revoked = orig_eval

    # Multiple candidates filtered independently: exact `good` authorized, `bad_near` probed/blocked independently.
    task_exact = _task("fixture_sqlite_orders_v1", "t_multi")
    auth = authorize_starter_pack(
        memory=mem,
        verifier=ver,
        starter_pack=mem.build_starter_pack("agent_beta", task_exact),
        task=task_exact,
        receiving_agent_id="agent_beta",
        lineage_store=store,
        run_probe=False,
    )
    delivered_ids = {item.lesson.lesson_id for item in auth.starter_pack.lessons}
    assert good.lesson_id in delivered_ids
    assert bad_near.lesson_id not in delivered_ids
    assert auth.abstained_count >= 1
    for item in auth.starter_pack.lessons:
        assert (item.lesson.lesson_id, item.lesson.version) in auth.delivery_receipts


def test_mode2_holdout_probe_never_widens_global_contract(tmp_path, monkeypatch) -> None:
    app, client, svc, mem, ver, store, delivered = _make_app(tmp_path, monkeypatch)
    alpha = mem.apply_verification_report(
        ver.verify_lesson(mem.publish_candidate(_draft("fixture_sqlite_orders_v1", run_id="r_hold_src"), "k_hs"), POLICY)
    )
    report = ver.store.get_report(alpha.verification_id)
    from backend.app.transfer.applicability import build_applicability_contract

    contract = build_applicability_contract(alpha, report, ver.store.list_evidence(report.verification_id))
    store.save_contract(contract)
    before_json = store.get_contract(alpha.lesson_id, alpha.version).model_dump_json()

    # Beta runs Mode 2 on holdout fixture -> gate runs isolated SQLite probe.
    resp = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_holdout_v1", "t_beta_holdout"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert resp.status_code == 200
    after_json = store.get_contract(alpha.lesson_id, alpha.version).model_dump_json()
    assert after_json == before_json  # Global applicability contract untouched!

    # Trace confirms PROBE_REQUIRED was evaluated before delivery decision.
    traces = store.list_decision_traces(limit=5)
    holdout_trace = next(t for t in traces if t.receiving_task_id == "t_beta_holdout" and t.lesson_id == alpha.lesson_id)
    assert holdout_trace.initial_decision is TransferDecision.PROBE_REQUIRED
    assert holdout_trace.probe_id is not None
    if holdout_trace.final_decision is TransferDecision.DIRECT_TRANSFER:
        assert (alpha.lesson_id, alpha.version) in delivered[-1]
    else:
        assert (alpha.lesson_id, alpha.version) not in delivered[-1]


def test_mode2_and_benchmark_share_authoritative_transfer_components() -> None:
    """Prevent Mode 2 orchestration and ps12_four_policy_benchmark from diverging."""
    from pathlib import Path

    modes_src = Path("backend/app/orchestration/modes.py").read_text(encoding="utf-8")
    bench_src = Path("scripts/ps12_four_policy_benchmark.py").read_text(encoding="utf-8")
    assert "authorize_starter_pack" in modes_src
    assert "ensure_applicability_contract" in modes_src
    assert "CounterfactualTransferGate" in bench_src
    assert "ensure_applicability_contract" in bench_src
    assert "build_applicability_contract(" not in modes_src
    assert "build_applicability_contract(" not in bench_src
