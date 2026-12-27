"""End-to-end PS12 hardening integration tests for:
- P0: Live Mode 2 performance-claim enforcement (correctness-only withheld for perf tasks)
- P0: Active unresolved material conflict blocking (+ fail-closed on conflict-check error)
- P1: Automatic, idempotent DERIVED_FROM lineage in live Mode 2 + revocation cascade
"""

from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.contracts.actions import CreateIndexAction, RetryWithBackoffAction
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
from backend.app.contracts.retrieval import RetrievalQuery
from backend.app.contracts.tasks import TaskContext
from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.conflicts.detection import ConflictFinding
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
from backend.app.memory.enums import (
    ConflictResolution,
    ConflictSeverity,
    ConflictStatus,
    ConflictType,
)
from backend.app.orchestration.dependency_container import build_container
from backend.app.transfer.applicability import build_applicability_contract
from backend.app.transfer.candidates import authorize_starter_pack
from backend.app.transfer.contracts import TransferDecision
from backend.app.verification.fixtures import QUERY_ID, get_fixture
from backend.app.verification.service import RealVerifier
from backend.tests.transfer._helpers import make_verified_lesson

POLICY = "verification-policy-2026.1"


def _task(fixture_id: str = "fixture_sqlite_orders_v1", task_id: str = "t_h1") -> TaskContext:
    f = get_fixture(fixture_id)
    return TaskContext(
        task_id=task_id,
        description="Optimize orders lookup query on customer_id.",
        fault_type=f.fault,
        database_engine=DatabaseEngine.SQLITE,
        database_version=sqlite3.sqlite_version,
        workload_profile=f.workload,
        fixture_id=fixture_id,
        query_template_id=QUERY_ID,
        table_ids=["orders"],
        row_count_band=f.row_count_band,
    )


def _correctness_only_draft(
    fixture_id: str,
    *,
    run_id: str,
    source_agent_id: str = "agent_alpha",
    title: str = "Correctness-only lesson",
) -> LessonDraft:
    f = get_fixture(fixture_id)
    action = (
        RetryWithBackoffAction(
            fixture_id=fixture_id,
            database_engine=DatabaseEngine.SQLITE,
            max_attempts=5,
            initial_delay_ms=20,
            maximum_delay_ms=100,
            deadline_ms=1000,
        )
        if f.fault is FaultType.LOCK_CONTENTION
        else CreateIndexAction(
            fixture_id=fixture_id,
            database_engine=DatabaseEngine.SQLITE,
            table_id="orders",
            column_ids=["customer_id"],
            expected_effects=["Preserve query correctness"],
        )
    )
    return LessonDraft(
        title=title,
        description="Verifies correctness only without an independently supported performance claim.",
        fault_type=f.fault,
        scope=LessonScope(
            database_engine=DatabaseEngine.SQLITE,
            fault_type=f.fault,
            workload_profile=f.workload,
            query_pattern=QUERY_ID,
            table_size_band=f.row_count_band,
        ),
        action=action,
        expected_effects=["Preserve result correctness"],
        claims=[
            LessonClaim(
                claim_id="corr_only",
                statement="The action preserves correct results in the registered fixture.",
                claim_type=ClaimType.CORRECTNESS,
                criticality=ClaimCriticality.CRITICAL,
                expected_observation="result correctness",
                required_evidence_types=[EvidenceType.SANDBOX_RUN],
            )
        ],
        provenance=Provenance(
            source_agent_id=source_agent_id,
            source_run_id=run_id,
            source_task_id="t_src",
            source_type=SourceType.STRUCTURED_LESSON,
            source_reference="hardening-test",
            prompt_version="test-v1",
            provider="test",
            model_id="test-model",
            execution_trace_reference=run_id,
        ),
    )


def _perf_draft(
    fixture_id: str = "fixture_sqlite_orders_v1",
    *,
    run_id: str = "r_perf_src",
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
            expected_effects=[f"reduce p95 lookup latency for {QUERY_ID}"],
        ),
        expected_effects=[f"reduce p95 lookup latency for {QUERY_ID}"],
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
            source_reference="hardening-test",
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

    delivered: list[list[tuple[str, int]]] = []
    real_run = container.runtime.run

    def _spy_run(*args, **kwargs):
        pack = kwargs.get("starter_pack")
        delivered.append([(h.lesson.lesson_id, h.lesson.version) for h in (pack.lessons if pack else [])])
        return real_run(*args, **kwargs)

    container.runtime.run = _spy_run
    return app, TestClient(app), svc, mem, ver, container.lineage_store, delivered


def test_mode2_enforces_performance_claim_for_perf_tasks_only(tmp_path, monkeypatch) -> None:
    app, client, svc, mem, ver, store, delivered = _make_app(tmp_path, monkeypatch)

    # 1. Correctness-only SLOW_QUERY lesson MUST be withheld in live Mode 2.
    slow_lesson, slow_rep, slow_ev = make_verified_lesson(
        mem,
        _correctness_only_draft("fixture_sqlite_orders_v1", run_id="r_corr_slow", title="Correctness-only orders index"),
        "k_corr_slow",
        performance_improved=True,
    )
    store.save_contract(build_applicability_contract(slow_lesson, slow_rep, slow_ev))

    slow_resp = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_slow_perf"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert slow_resp.status_code == 200, slow_resp.text
    assert delivered[-1] == []
    assert slow_resp.json()["applied_lesson"] is None
    traces = store.list_decision_traces(limit=5)
    t_slow = next(t for t in traces if t.receiving_task_id == "t_slow_perf")
    assert t_slow.final_decision is TransferDecision.ABSTAIN
    assert "performance_claim_not_verified" in t_slow.mismatched_preconditions

    # 2. Correctness-only LOCK_CONTENTION (resilience) lesson IS allowed — no false perf gate!
    lock_lesson, lock_rep, lock_ev = make_verified_lesson(
        mem,
        _correctness_only_draft("fixture_sqlite_lock_v1", run_id="r_corr_lock", title="Correctness-only lock retry"),
        "k_corr_lock",
        performance_improved=False,
    )
    store.save_contract(build_applicability_contract(lock_lesson, lock_rep, lock_ev))
    lock_task = _task("fixture_sqlite_lock_v1", "t_lock_resilience")
    auth = authorize_starter_pack(
        memory=mem,
        verifier=ver,
        starter_pack=mem.build_starter_pack("agent_beta", lock_task),
        task=lock_task,
        receiving_agent_id="agent_beta",
        lineage_store=store,
        run_probe=False,
    )
    assert any(h.lesson.lesson_id == lock_lesson.lesson_id for h in auth.starter_pack.lessons)


def test_unresolved_material_conflict_blocks_transfer_until_resolved_or_dismissed(tmp_path, monkeypatch) -> None:
    app, client, svc, mem, ver, store, delivered = _make_app(tmp_path, monkeypatch)
    l1, r1, e1 = make_verified_lesson(mem, _perf_draft(run_id="r_c1", title="Index option A"), "k_c1")
    l2, r2, e2 = make_verified_lesson(mem, _perf_draft(run_id="r_c2", title="Index option B"), "k_c2")
    store.save_contract(build_applicability_contract(l1, r1, e1))
    store.save_contract(build_applicability_contract(l2, r2, e2))

    # Record an OPEN material conflict between l1@v1 and l2@v1.
    finding = ConflictFinding(
        conflict_type=ConflictType.CONTRADICTORY_CLAIMS,
        severity=ConflictSeverity.HIGH,
        lesson=(l1.lesson_id, l1.version),
        other=(l2.lesson_id, l2.version),
        description="Conflicting performance claim on orders(customer_id).",
        evidence={"detector": "test"},
    )
    saved = svc.conflicts.record_finding(finding, detected_by="conflict_reviewer_test")
    cid = saved.record.conflict_id

    # OPEN -> NEITHER lesson may be delivered in Mode 2!
    r_open = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_conf_open"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert r_open.status_code == 200
    assert delivered[-1] == []

    # UNDER_REVIEW -> STILL blocked!
    svc.conflicts.start_review(cid, actor="rev_1", reason="Investigating")
    r_rev = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_conf_rev"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert r_rev.status_code == 200
    assert delivered[-1] == []

    # RESOLVED -> eligible again!
    svc.conflicts.resolve(
        cid,
        ConflictResolution.KEEP_BOTH_SCOPED,
        notes="Confirmed compatible under distinct fixture scoping.",
        actor="rev_1",
    )
    r_res = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_conf_res"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert r_res.status_code == 200
    assert {lid for lid, _ in delivered[-1]} == {l1.lesson_id, l2.lesson_id}

    # Harmless DUPLICATE_LESSON conflict must NOT block transfer!
    dup_finding = ConflictFinding(
        conflict_type=ConflictType.DUPLICATE_LESSON,
        severity=ConflictSeverity.LOW,
        lesson=(l1.lesson_id, l1.version),
        other=(l2.lesson_id, l2.version),
        description="Similar wording.",
        evidence={"similarity": 0.9},
    )
    svc.conflicts.record_finding(dup_finding, detected_by="conflict_reviewer_test")
    r_dup = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_conf_dup"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert r_dup.status_code == 200
    assert l1.lesson_id in {lid for lid, _ in delivered[-1]}

    # Conflict repository exception -> FAIL CLOSED!
    orig_list = svc.conflicts.list_conflicts
    svc.conflicts.list_conflicts = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("conflict db unavailable"))
    r_err = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_conf_err"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=False, request_verification=False),
        ).model_dump(mode="json"),
    )
    assert r_err.status_code == 200
    assert delivered[-1] == []
    svc.conflicts.list_conflicts = orig_list


def test_mode2_records_real_derived_from_lineage_idempotently_and_revokes_child(tmp_path, monkeypatch) -> None:
    app, client, svc, mem, ver, store, delivered = _make_app(tmp_path, monkeypatch)
    parent, rep_p, ev_p = make_verified_lesson(mem, _perf_draft(run_id="r_parent_auto"), "k_parent_auto")
    store.save_contract(build_applicability_contract(parent, rep_p, ev_p))

    # Beta applies parent via Mode 2 AND publishes a newly extracted child lesson!
    beta_resp = client.post(
        "/api/v1/modes/solve-and-verify",
        json=Mode2Request(
            task=_task("fixture_sqlite_orders_v1", "t_derive_beta"),
            agent_id="agent_beta",
            execution_policy=ExecutionPolicy(publish_candidate=True, request_verification=True),
        ).model_dump(mode="json"),
    )
    assert beta_resp.status_code == 200, beta_resp.text
    beta_body = beta_resp.json()
    assert beta_body["applied_lesson"] is not None, f"lims={beta_body['limitations']} mu={beta_body['memory_usage']}"
    assert beta_body["applied_lesson"]["lesson_id"] == parent.lesson_id
    child = beta_body["candidate"]
    assert child is not None and child["lesson_id"] != parent.lesson_id

    # Real DERIVED_FROM edge must exist automatically (never manually seeded in this test!).
    lin = store.get_lineage(parent.lesson_id)
    derived_edges = [
        e for e in lin["edges"]
        if e["edge_type"] == "DERIVED_FROM"
        and e["source_id"] == parent.lesson_id
        and e["target_id"] == child["lesson_id"]
    ]
    assert len(derived_edges) == 1

    # Idempotency: recording the exact same edge again returns the existing edge ID.
    same_edge = store.record_derivation(
        parent_lesson_id=parent.lesson_id,
        parent_version=parent.version,
        child_lesson_id=child["lesson_id"],
        child_version=child["version"],
    )
    assert same_edge.edge_id == derived_edges[0]["edge_id"]

    # Revoking parent cascades to child -> QUARANTINED + unretrievable + closure = 1.0!
    rev = client.post(
        "/api/v1/transfer/revoke",
        json={"lesson_id": parent.lesson_id, "lesson_version": parent.version, "reason": "Parent invalidated"},
    )
    assert rev.status_code == 200, rev.text
    rev_body = rev.json()
    assert rev_body["state_closure"] == 1.0
    assert rev_body["holder_closure"] == 1.0
    assert len(rev_body["withdrawn_lessons"]) == 2
    assert mem.get_lesson(child["lesson_id"], child["version"]).lifecycle_status is LessonLifecycleStatus.QUARANTINED
    post_ret = mem.retrieve_lessons(
        RetrievalQuery(
            request_id="req_post_revoke_child",
            agent_id="agent_beta",
            task_context=_task("fixture_sqlite_orders_v1", "t_post_rev"),
            query_text="orders customer_id index",
            top_k=5,
        )
    )
    assert child["lesson_id"] not in {r.lesson.lesson_id for r in post_ret.results}
