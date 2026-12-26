"""Counterfactual Transfer Gate: deterministic DIRECT_TRANSFER / PROBE_REQUIRED / ABSTAIN.

When core applicability holds but an envelope condition is unknown/untested (e.g. a
different fixture variant or engine version), the gate NEVER guesses — it requests
and executes an isolated counterfactual probe on a fresh disposable SQLite copy via
the existing ``Sandbox`` before allowing or refusing transfer.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.app.contracts.actions import ActionSpec
from backend.app.contracts.enums import ToolExecutionStatus
from backend.app.contracts.lessons import LessonRecord
from backend.app.contracts.tasks import TaskContext
from backend.app.transfer.applicability import evaluate_applicability, task_fingerprint
from backend.app.transfer.contracts import (
    ApplicabilityContract,
    CounterfactualProbeResult,
    TransferDecision,
    TransferDecisionTrace,
)
from backend.app.transfer.lineage import LineageStore


def _rebind_action(action: ActionSpec, task: TaskContext) -> ActionSpec:
    """Rebind only fixture_id to the receiving task's registered fixture."""
    return action.model_copy(update={"fixture_id": task.fixture_id})


class CounterfactualTransferGate:
    """Deterministic transfer-safety gate with isolated disposable-SQLite probing."""

    def __init__(self, *, lineage_store: LineageStore | None = None) -> None:
        self._lineage = lineage_store

    def evaluate(
        self,
        *,
        lesson: LessonRecord,
        contract: ApplicabilityContract | None,
        task: TaskContext,
        receiving_agent_id: str,
        sandbox: Any | None = None,
        run_probe: bool = True,
        require_performance_claim: bool = False,
        probe_eligible: bool = True,
    ) -> tuple[TransferDecisionTrace, CounterfactualProbeResult | None]:
        revoked = (
            self._lineage.is_revoked(lesson.lesson_id, lesson.version)
            if self._lineage is not None
            else False
        )
        initial_decision, matched, mismatched, unknown, rationale = evaluate_applicability(
            contract,
            task,
            lifecycle_status=lesson.lifecycle_status,
            is_revoked=revoked,
            require_performance_claim=require_performance_claim,
            probe_eligible=probe_eligible,
        )

        final_decision = initial_decision
        probe_result: CounterfactualProbeResult | None = None
        probe_id: str | None = None
        probe_outcome: str | None = None

        if initial_decision is TransferDecision.PROBE_REQUIRED and run_probe and sandbox is not None:
            probe_result = self._run_probe(lesson=lesson, task=task, sandbox=sandbox)
            probe_id = probe_result.probe_id
            probe_outcome = probe_result.status
            final_decision = probe_result.decision_after_probe
            rationale = f"{rationale} Counterfactual probe ({probe_id}): {probe_result.rationale}"
            if self._lineage is not None:
                self._lineage.save_probe(probe_result)

        evidence_refs: list[str] = []
        if contract is not None:
            evidence_refs.append(contract.verification_report_id)
        if probe_id is not None:
            evidence_refs.append(probe_id)

        trace = TransferDecisionTrace(
            trace_id=f"xfer_{uuid.uuid4().hex[:20]}",
            lesson_id=lesson.lesson_id,
            lesson_version=lesson.version,
            receiving_agent_id=receiving_agent_id,
            receiving_task_id=task.task_id,
            receiving_task_fingerprint=task_fingerprint(task),
            matched_preconditions=matched,
            mismatched_preconditions=mismatched,
            unknown_preconditions=unknown,
            evidence_references=evidence_refs,
            initial_decision=initial_decision,
            final_decision=final_decision,
            rationale=rationale[:1000],
            probe_id=probe_id,
            probe_outcome=probe_outcome,
        )
        if self._lineage is not None:
            self._lineage.save_decision_trace(trace)
        return trace, probe_result

    def _run_probe(
        self,
        *,
        lesson: LessonRecord,
        task: TaskContext,
        sandbox: Any,
    ) -> CounterfactualProbeResult:
        probe_id = f"probe_{uuid.uuid4().hex[:20]}"
        rebound = _rebind_action(lesson.draft.action, task)
        try:
            detail = sandbox.experiment(rebound, fixture_id=task.fixture_id, task=task)
            metrics = detail.get("metrics") or {}
            status = str(detail.get("status") or ToolExecutionStatus.FAILED.value)
            correct = metrics.get("correct") == 1
            improved = metrics.get("improved") == 1
            conclusive = metrics.get("performance_conclusive") == 1
            plan_changed = bool(metrics.get("plan_changed") == 1) if "plan_changed" in metrics else None
            stats_changed = bool(metrics.get("stats_changed") == 1) if "stats_changed" in metrics else None
            write_ratio = (
                float(metrics["write_overhead_ratio"])
                if isinstance(metrics.get("write_overhead_ratio"), (int, float))
                else None
            )
            speedup = float(metrics["speedup"]) if isinstance(metrics.get("speedup"), (int, float)) else None
            base_ms = float(metrics["baseline_ms"]) if isinstance(metrics.get("baseline_ms"), (int, float)) else None
            cand_ms = float(metrics["candidate_ms"]) if isinstance(metrics.get("candidate_ms"), (int, float)) else None
            workload_val = task.workload_profile.value.lower()
            write_budget = 1.10 if workload_val == "write_heavy" else 1.50
            write_budget_ok = write_ratio is None or write_ratio <= write_budget

            if (
                status == ToolExecutionStatus.COMPLETED.value
                and correct
                and conclusive
                and improved
                and write_budget_ok
            ):
                decision_after = TransferDecision.DIRECT_TRANSFER
                rationale = (
                    f"Isolated counterfactual probe passed (correct=True, conclusive=True, improved=True, "
                    f"speedup={speedup:.2f}x)."
                    if speedup is not None
                    else "Isolated counterfactual probe passed (correct=True, conclusive=True, improved=True)."
                )
            elif not correct:
                decision_after = TransferDecision.ABSTAIN
                rationale = "Probe detected correctness violation; abstaining from transfer."
            elif not write_budget_ok:
                decision_after = TransferDecision.ABSTAIN
                rationale = (
                    f"Probe write overhead ({write_ratio:.2f}x) exceeded workload budget ({write_budget:.2f}x); "
                    "abstaining from transfer."
                )
            elif not conclusive:
                decision_after = TransferDecision.ABSTAIN
                rationale = "Probe measurement was inconclusive; abstaining instead of guessing."
            else:
                decision_after = TransferDecision.ABSTAIN
                rationale = "Probe did not establish objective improvement in receiving environment; abstaining."

            return CounterfactualProbeResult(
                probe_id=probe_id,
                lesson_id=lesson.lesson_id,
                lesson_version=lesson.version,
                task_fixture_id=task.fixture_id,
                receiving_task_fingerprint=task_fingerprint(task),
                receiving_workload=workload_val,
                receiving_engine_version=task.database_version,
                action_type=rebound.action_id.value,
                baseline_median_ms=base_ms,
                candidate_median_ms=cand_ms,
                speedup=speedup,
                write_overhead_ratio=write_ratio,
                write_overhead_budget=write_budget,
                correct=correct,
                plan_changed=plan_changed,
                stats_changed=stats_changed,
                performance_conclusive=conclusive,
                improved=improved,
                status=status,
                decision_after_probe=decision_after,
                rationale=rationale,
                evidence_payload={
                    "fixture": detail.get("fixture"),
                    "metrics": metrics,
                    "baseline_plan": (detail.get("baseline") or {}).get("plan"),
                    "candidate_plan": (detail.get("candidate") or {}).get("plan"),
                },
            )
        except Exception as exc:
            return CounterfactualProbeResult(
                probe_id=probe_id,
                lesson_id=lesson.lesson_id,
                lesson_version=lesson.version,
                task_fixture_id=task.fixture_id,
                receiving_task_fingerprint=task_fingerprint(task),
                receiving_workload=task.workload_profile.value.lower(),
                receiving_engine_version=task.database_version,
                action_type=rebound.action_id.value,
                status=ToolExecutionStatus.FAILED.value,
                decision_after_probe=TransferDecision.ABSTAIN,
                rationale=f"Counterfactual probe failed safely ({type(exc).__name__}); abstaining.",
            )


__all__ = ["CounterfactualTransferGate"]
