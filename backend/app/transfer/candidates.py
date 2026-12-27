"""Two-stage gate-aware candidate discovery and authorization for Mode 2 and benchmarks.

Stage A (``discover_gate_candidates``):
    Bounded, deterministic, trust-preserving discovery of narrowly relevant cross-agent
    ``VERIFIED`` lessons (never ``CANDIDATE``, ``QUARANTINED``, ``DEPRECATED``, revoked,
    or ``pending_memory_sync``). Candidate content is visible ONLY to the backend transfer
    gate — never to ``AgentRuntime`` or any LLM prompt.

Stage B (``authorize_starter_pack``):
    Evaluates every candidate through ``CounterfactualTransferGate``. Only lessons
    receiving ``DIRECT_TRANSFER`` (exact match or passed isolated counterfactual probe)
    are recorded with a ``DELIVERED_TO`` receipt and placed into the authorized
    ``StarterPack`` passed to ``AgentRuntime``. Failures fail CLOSED.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.contracts.enums import FaultType, LessonLifecycleStatus, ScopeMatchLevel
from backend.app.contracts.lessons import LessonRecord, LessonReference
from backend.app.contracts.retrieval import (
    ExcludedLesson,
    RelevanceComponents,
    RetrievalResult,
    StarterPack,
)
from backend.app.contracts.tasks import TaskContext
from backend.app.domain.scope import check_lesson_scope
from backend.app.memory.enums import ConflictStatus, ConflictType
from backend.app.transfer.applicability import build_applicability_contract, task_fingerprint
from backend.app.transfer.contracts import (
    ApplicabilityContract,
    CounterfactualProbeResult,
    TransferDecision,
    TransferDecisionTrace,
)
from backend.app.transfer.gate import CounterfactualTransferGate
from backend.app.transfer.lineage import LineageStore
from backend.app.verification.service import RealVerifier

ELIGIBLE_CANDIDATE_STATUSES = frozenset({LessonLifecycleStatus.VERIFIED, LessonLifecycleStatus.CONDITIONAL})
PERFORMANCE_FAULT_TYPES = frozenset(
    {
        FaultType.SLOW_QUERY,
        FaultType.STALE_STATISTICS,
        FaultType.REPEATED_SAFE_READS,
    }
)
ACTIVE_CONFLICT_STATUSES = frozenset({ConflictStatus.OPEN, ConflictStatus.UNDER_REVIEW})
MATERIAL_CONFLICT_TYPES = frozenset(
    {
        ConflictType.CONTRADICTORY_CLAIMS,
        ConflictType.CONTRADICTORY_ACTIONS,
        ConflictType.OUTCOME_CONTRADICTION,
        ConflictType.VERIFICATION_DISAGREEMENT,
    }
)


def _has_active_material_conflict(memory: Any, lesson_id: str, lesson_version: int) -> tuple[bool, str | None]:
    """Fail-closed check for unresolved material conflicts bound to this exact version.

    Harmless ``DUPLICATE_LESSON`` and ``OVERLAPPING_SCOPE`` findings do NOT block transfer.
    """
    if not isinstance(memory, LiveMemoryAdapter):
        return False, None
    try:
        conflicts = memory.services.conflicts.list_conflicts(
            lesson_id=lesson_id,
            current_only=True,
            limit=200,
        )
    except Exception as exc:
        return True, f"conflict_check_failed:{type(exc).__name__}"
    for conflict in conflicts:
        if conflict.status not in ACTIVE_CONFLICT_STATUSES:
            continue
        if conflict.conflict_type not in MATERIAL_CONFLICT_TYPES:
            continue
        matches_primary = conflict.lesson_id == lesson_id and conflict.lesson_version == lesson_version
        matches_other = (
            conflict.other_lesson_id == lesson_id and conflict.other_lesson_version == lesson_version
        )
        if matches_primary or matches_other:
            return True, f"active_material_conflict:{conflict.conflict_type.value}:{conflict.conflict_id}"
    return False, None


@dataclass(frozen=True)
class GateEvaluationRecord:
    """One candidate's full backend evaluation and authorization outcome."""

    lesson: LessonRecord
    trace: TransferDecisionTrace | None
    probe: CounterfactualProbeResult | None
    authorized: bool
    delivery_id: str | None
    events: list[str]
    error: str | None = None


@dataclass
class StarterPackAuthorization:
    """Authorized starter pack plus audit records for Mode 2 & benchmark parity."""

    starter_pack: StarterPack
    delivery_receipts: dict[tuple[str, int], str] = field(default_factory=dict)
    evaluations: list[GateEvaluationRecord] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    candidate_count: int = 0
    authorized_count: int = 0
    abstained_count: int = 0
    probe_count: int = 0


def ensure_applicability_contract(
    *,
    lesson: LessonRecord,
    verifier: Any,
    lineage_store: LineageStore,
) -> ApplicabilityContract | None:
    """Return existing contract or build & persist it from real verifier evidence."""
    contract = lineage_store.get_contract(lesson.lesson_id, lesson.version)
    if contract is not None:
        if contract.lesson_id == lesson.lesson_id and contract.lesson_version == lesson.version:
            return contract
        return None
    if lesson.verification_id and isinstance(verifier, RealVerifier):
        report = verifier.store.get_report(lesson.verification_id)
        if report is not None and report.lesson_id == lesson.lesson_id and report.lesson_version == lesson.version:
            ev_rows = verifier.store.list_evidence(report.verification_id)
            contract = build_applicability_contract(lesson, report, ev_rows)
            lineage_store.save_contract(contract)
            return contract
    return None


def _pending_sync_keys(lineage_store: LineageStore | None) -> set[tuple[str, int]]:
    if lineage_store is None:
        return set()
    return {(item["lesson_id"], int(item["lesson_version"])) for item in lineage_store.list_pending_sync()}


def _is_blocked_by_lineage(lesson: LessonRecord, lineage_store: LineageStore | None, pending: set[tuple[str, int]]) -> bool:
    if lineage_store is None:
        return False
    if (lesson.lesson_id, lesson.version) in pending:
        return True
    return lineage_store.is_revoked(lesson.lesson_id, lesson.version)


def _to_reference(lesson: LessonRecord, task: TaskContext) -> LessonReference:
    compatible, _ = check_lesson_scope(lesson.draft, task)
    return LessonReference(
        lesson_id=lesson.lesson_id,
        version=lesson.version,
        title=lesson.draft.title,
        lifecycle_status=lesson.lifecycle_status,
        scope_match=ScopeMatchLevel.COMPATIBLE if compatible else ScopeMatchLevel.INCOMPATIBLE,
    )


def _to_retrieval_result(
    lesson: LessonRecord,
    task: TaskContext,
    *,
    rank: int,
    explanation: str,
    limitations: list[str],
    existing: RetrievalResult | None = None,
) -> RetrievalResult:
    if existing is not None:
        return existing.model_copy(update={"rank": rank, "scope_match_explanation": explanation[:1000]})
    return RetrievalResult(
        lesson=_to_reference(lesson, task),
        lesson_draft=lesson.draft,
        rank=rank,
        relevance_components=RelevanceComponents(
            semantic_similarity=1.0,
            scope_compatibility=1.0,
            lifecycle_factor=1.0 if lesson.lifecycle_status is LessonLifecycleStatus.VERIFIED else 0.6,
            combined=1.0 if lesson.lifecycle_status is LessonLifecycleStatus.VERIFIED else 0.6,
        ),
        scope_match_explanation=explanation[:1000],
        limitations=limitations[:10],
        verification_reference=lesson.verification_id,
    )


def discover_gate_candidates(
    *,
    memory: Any,
    starter_pack: StarterPack,
    task: TaskContext,
    receiving_agent_id: str,
    lineage_store: LineageStore | None = None,
    max_candidates: int = 10,
) -> tuple[list[tuple[LessonRecord, RetrievalResult | None]], list[ExcludedLesson]]:
    """Bounded Stage-A candidate discovery preserving Member 2 trust boundaries."""
    pending = _pending_sync_keys(lineage_store)
    seen: set[tuple[str, int]] = set()
    candidates: list[tuple[LessonRecord, RetrievalResult | None]] = []
    excluded: list[ExcludedLesson] = []

    def _consider(lesson: LessonRecord, existing: RetrievalResult | None) -> None:
        key = (lesson.lesson_id, lesson.version)
        if key in seen or len(candidates) >= max_candidates:
            return
        if lesson.lifecycle_status not in ELIGIBLE_CANDIDATE_STATUSES:
            excluded.append(
                ExcludedLesson(
                    lesson_id=lesson.lesson_id,
                    version=lesson.version,
                    reason=f"lifecycle_ineligible:{lesson.lifecycle_status.value}",
                )
            )
            return
        if not lesson.verification_id:
            excluded.append(
                ExcludedLesson(
                    lesson_id=lesson.lesson_id,
                    version=lesson.version,
                    reason="missing_verification_reference",
                )
            )
            return
        if _is_blocked_by_lineage(lesson, lineage_store, pending):
            excluded.append(
                ExcludedLesson(
                    lesson_id=lesson.lesson_id,
                    version=lesson.version,
                    reason="lesson_revoked_or_pending_sync",
                )
            )
            return
        conflict_blocked, conflict_reason = _has_active_material_conflict(
            memory, lesson.lesson_id, lesson.version
        )
        if conflict_blocked:
            excluded.append(
                ExcludedLesson(
                    lesson_id=lesson.lesson_id,
                    version=lesson.version,
                    reason=(conflict_reason or "active_material_conflict")[:500],
                )
            )
            return
        # Own private knowledge is separate; gate governs cross-agent shared transfer.
        if lesson.draft.provenance.source_agent_id == receiving_agent_id and existing is None:
            return
        # Narrow relevance filter: same fault_type and same database_engine only.
        if (
            lesson.draft.fault_type != task.fault_type
            or lesson.draft.action.database_engine != task.database_engine
        ):
            return
        seen.add(key)
        candidates.append((lesson, existing))

    # 1. Start with Member 2's strict starter-pack hits (already VERIFIED & compatible).
    for hit in starter_pack.lessons:
        try:
            rec = memory.get_lesson(hit.lesson.lesson_id, hit.lesson.version)
        except Exception:
            excluded.append(
                ExcludedLesson(
                    lesson_id=hit.lesson.lesson_id,
                    version=hit.lesson.version,
                    reason="lesson_unavailable_for_gate",
                )
            )
            continue
        _consider(rec, hit)

    # 2. Bounded near-boundary cross-agent discovery of VERIFIED lessons only.
    #    Lets the gate evaluate & explicitly abstain on write-heavy near-misses or
    #    probe eligible holdouts — WITHOUT sending instructions to AgentRuntime.
    if isinstance(memory, LiveMemoryAdapter) and len(candidates) < max_candidates:
        try:
            listed = memory.services.lessons.list_lessons(
                lifecycle_status=LessonLifecycleStatus.VERIFIED,
                limit=min(20, max_candidates * 2),
            )
        except Exception:
            listed = []
        for rec, _tier in listed:
            if len(candidates) >= max_candidates:
                break
            _consider(rec, None)

    return candidates, excluded


def authorize_starter_pack(
    *,
    memory: Any,
    verifier: Any,
    starter_pack: StarterPack,
    task: TaskContext,
    receiving_agent_id: str,
    lineage_store: LineageStore,
    run_probe: bool = True,
    max_candidates: int = 10,
    require_performance_claim: bool | None = None,
) -> StarterPackAuthorization:
    """Run Stage A discovery + Stage B gate authorization (strictly fail-closed)."""
    needs_performance_claim = (
        task.fault_type in PERFORMANCE_FAULT_TYPES
        if require_performance_claim is None
        else require_performance_claim
    )
    candidates, discovery_excluded = discover_gate_candidates(
        memory=memory,
        starter_pack=starter_pack,
        task=task,
        receiving_agent_id=receiving_agent_id,
        lineage_store=lineage_store,
        max_candidates=max_candidates,
    )
    gate = CounterfactualTransferGate(lineage_store=lineage_store)
    sandbox = verifier.action_executor if isinstance(verifier, RealVerifier) else None
    fp = task_fingerprint(task)

    authorized_lessons: list[RetrievalResult] = []
    delivery_receipts: dict[tuple[str, int], str] = {}
    evaluations: list[GateEvaluationRecord] = []
    excluded_all: list[ExcludedLesson] = list(starter_pack.excluded_lessons) + list(discovery_excluded)
    events: list[str] = []
    notes: list[str] = []
    abstained_count = 0
    probe_count = 0

    for lesson, existing_hit in candidates:
        ev_list = [f"candidate_found:{lesson.lesson_id}@v{lesson.version}"]
        try:
            contract = ensure_applicability_contract(
                lesson=lesson,
                verifier=verifier,
                lineage_store=lineage_store,
            )
            trace, probe = gate.evaluate(
                lesson=lesson,
                contract=contract,
                task=task,
                receiving_agent_id=receiving_agent_id,
                sandbox=sandbox,
                run_probe=bool(run_probe and sandbox is not None),
                require_performance_claim=needs_performance_claim,
            )
            ev_list.append(
                f"gate_evaluated:{lesson.lesson_id}@v{lesson.version}:{trace.final_decision.value}"
            )
            if probe is not None:
                probe_count += 1
                ev_list.append(
                    f"probe_executed:{probe.probe_id}:{probe.decision_after_probe.value}"
                )

            if trace.final_decision is TransferDecision.DIRECT_TRANSFER:
                # Re-verify revocation and unresolved material conflicts immediately before delivery.
                if lineage_store.is_revoked(lesson.lesson_id, lesson.version):
                    raise RuntimeError("lesson_revoked_before_delivery")
                conflict_now, conflict_reason = _has_active_material_conflict(
                    memory, lesson.lesson_id, lesson.version
                )
                if conflict_now:
                    raise RuntimeError(conflict_reason or "active_material_conflict_before_delivery")
                delivery_id = lineage_store.record_delivery(
                    lesson_id=lesson.lesson_id,
                    lesson_version=lesson.version,
                    agent_id=receiving_agent_id,
                    pack_id=starter_pack.pack_id,
                )
                key = (lesson.lesson_id, lesson.version)
                delivery_receipts[key] = delivery_id
                ev_list.append(f"transfer_authorized:{lesson.lesson_id}@v{lesson.version}")
                ev_list.append(f"lesson_delivered:{lesson.lesson_id}@v{lesson.version}:{delivery_id}")

                lims = [f"gate_decision={trace.final_decision.value}", f"task_fp={fp}"]
                if probe is not None:
                    lims.append(f"context_probe={probe.probe_id}:scoped_only")
                authorized_lessons.append(
                    _to_retrieval_result(
                        lesson,
                        task,
                        rank=len(authorized_lessons) + 1,
                        explanation=trace.rationale,
                        limitations=lims,
                        existing=existing_hit,
                    )
                )
                evaluations.append(
                    GateEvaluationRecord(
                        lesson=lesson,
                        trace=trace,
                        probe=probe,
                        authorized=True,
                        delivery_id=delivery_id,
                        events=ev_list,
                    )
                )
                notes.append(
                    f"gate={trace.final_decision.value} lesson={lesson.lesson_id}@v{lesson.version} "
                    f"delivery={delivery_id}" + (f" probe={probe.probe_id}" if probe else "")
                )
            else:
                abstained_count += 1
                reason_tag = f"gate_{trace.final_decision.value.lower()}"
                excluded_all.append(
                    ExcludedLesson(
                        lesson_id=lesson.lesson_id,
                        version=lesson.version,
                        reason=f"{reason_tag}: {trace.rationale[:240]}",
                    )
                )
                evaluations.append(
                    GateEvaluationRecord(
                        lesson=lesson,
                        trace=trace,
                        probe=probe,
                        authorized=False,
                        delivery_id=None,
                        events=ev_list,
                    )
                )
                notes.append(
                    f"gate={trace.final_decision.value} lesson={lesson.lesson_id}@v{lesson.version} "
                    f"blocked" + (f" probe={probe.probe_id}" if probe else "")
                )
        except Exception as exc:
            # Strict fail-closed invariant: a gate exception NEVER authorizes delivery.
            abstained_count += 1
            err_name = type(exc).__name__
            ev_list.append(f"gate_failed_closed:{lesson.lesson_id}@v{lesson.version}:{err_name}")
            excluded_all.append(
                ExcludedLesson(
                    lesson_id=lesson.lesson_id,
                    version=lesson.version,
                    reason=f"gate_error_fail_closed:{err_name}",
                )
            )
            evaluations.append(
                GateEvaluationRecord(
                    lesson=lesson,
                    trace=None,
                    probe=None,
                    authorized=False,
                    delivery_id=None,
                    events=ev_list,
                    error=err_name,
                )
            )
            notes.append(f"gate=ERROR_FAIL_CLOSED lesson={lesson.lesson_id}@v{lesson.version} err={err_name}")
        events.extend(ev_list)

    # Hard authorization assertion: no lesson may enter the returned pack without a delivery receipt.
    verified_lessons = [
        item
        for item in authorized_lessons
        if (item.lesson.lesson_id, item.lesson.version) in delivery_receipts
    ]
    onboarding = list(starter_pack.onboarding_notes)
    if notes:
        onboarding.append(
            f"Evidence-bounded gate evaluated {len(candidates)} candidate(s): "
            f"{len(verified_lessons)} authorized, {abstained_count} blocked, {probe_count} probe(s)."
        )
    authorized_pack = starter_pack.model_copy(
        update={
            "lessons": verified_lessons[:10],
            "excluded_lessons": excluded_all[:20],
            "onboarding_notes": onboarding[:10],
        }
    )
    return StarterPackAuthorization(
        starter_pack=authorized_pack,
        delivery_receipts=delivery_receipts,
        evaluations=evaluations,
        events=events,
        notes=notes,
        candidate_count=len(candidates),
        authorized_count=len(verified_lessons),
        abstained_count=abstained_count,
        probe_count=probe_count,
    )


__all__ = [
    "GateEvaluationRecord",
    "StarterPackAuthorization",
    "authorize_starter_pack",
    "discover_gate_candidates",
    "ensure_applicability_contract",
]
