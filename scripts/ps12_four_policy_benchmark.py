"""4-policy PS12 population benchmark (576 executions: 4 policies x 3 seeds x 48 tasks).

Compares on the exact frozen ``data/benchmark/ps12_v1.json`` dataset and identical
``schedule(seed)`` task sequences:
  1. ``no_sharing``
  2. ``unchecked_sharing``
  3. ``trustmemory_current`` (matches ``longitudinal.py``'s ``trustmemory`` policy)
  4. ``trustmemory_evidence_bounded`` (adds Verified Applicability Contracts,
     CounterfactualTransferGate with isolated SQLite probing, and LineageStore)

Does NOT modify ``ps12_v1.json``, ``longitudinal.py``, verifier thresholds, or
transfer-gate thresholds. Reports safety decisions separately from task outcomes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sqlite3
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

from pydantic import TypeAdapter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.contracts.actions import ActionSpec
from backend.app.contracts.enums import LessonLifecycleStatus
from backend.app.contracts.retrieval import OutcomeFeedback, RetrievalQuery
from backend.app.domain.scope import check_lesson_scope
from backend.app.evaluation.dataset import DIAGNOSTIC_ACTIONS, action_for, draft_for, load_dataset, task_for
from backend.app.evaluation.longitudinal import (
    INJECTIONS,
    JOIN_POINTS,
    SEEDS,
    TASK_COUNT,
    _identifier,
    _provenance,
    _record_episode,
    schedule,
)
from backend.app.evaluation.runner import BUDGET, ELIGIBLE, POLICY, _attempt, first_adaptation, ratio
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
from backend.app.transfer import (
    CounterfactualTransferGate,
    LineageStore,
    TransferDecision,
    authorize_starter_pack,
    build_applicability_contract,
    ensure_applicability_contract,
)
from backend.app.verification.service import RealVerifier

POLICIES = ("no_sharing", "unchecked_sharing", "trustmemory_current", "trustmemory_evidence_bounded")
EXPECTED_SHA256 = "2b420e7a7c531a53458fd998db3f88f755ec17bd698332420ac24afecb59d05f"


def _publish_with_contract(memory, verifier, lineage_store, draft, key, *, build_contract: bool) -> dict:
    candidate = memory.publish_candidate(draft, key)
    report = verifier.verify_lesson(candidate, POLICY)
    updated = memory.apply_verification_report(report)
    if build_contract and updated.lifecycle_status.value in ELIGIBLE:
        ensure_applicability_contract(
            lesson=updated,
            verifier=verifier,
            lineage_store=lineage_store,
        )
    return {
        "lesson_id": updated.lesson_id,
        "version": updated.version,
        "status": updated.lifecycle_status.value,
        "verification_id": report.verification_id,
        "evidence_ids": [e for c in report.claim_assessments for e in c.evidence_ids],
    }


def _policy_order(seed_index: int) -> list[str]:
    """Rotate execution order across seeds to counterbalance host drift."""
    shift = seed_index % len(POLICIES)
    return list(POLICIES[shift:] + POLICIES[:shift])


def run_policy(dataset, verifier, policy: str, seed: int, root: Path, run_id: str) -> dict:
    db_path = root / f"{seed}_{policy}.sqlite3"
    services = MemoryServices.from_database(
        MemoryDatabase(MemoryDatabaseSettings(path=db_path)),
        policy_version=POLICY,
        strict_eligibility=True,
    )
    memory = LiveMemoryAdapter(services)
    lineage_store = LineageStore(f"{db_path}.transfer.sqlite3") if policy == "trustmemory_evidence_bounded" else None
    gate = CounterfactualTransferGate(lineage_store=lineage_store) if lineage_store is not None else None

    cases = {case.case_id: case for case in dataset.cases}
    base = dataset.cases[0]
    unchecked = []
    injected_keys: set[str] = set()
    rows = []
    published: set[tuple[str, str]] = set()
    prior_success: set[str] = set()
    injections = []
    publications = []
    verification_calls = 0
    probe_calls = 0

    for entry in schedule(seed):
        step, agent, fixture = entry["step"], entry["agent"], entry["fixture_id"]
        attempt_id = _identifier(run_id, seed, policy, step)
        task = task_for(base.model_copy(update={"fixture_id": fixture}), f"{attempt_id}_task")

        if entry["injection"]:
            case = cases[entry["injection"]]
            contribution = draft_for(case, task_for(case, f"{attempt_id}_external"))
            injection = {
                "step": step,
                "case_id": case.case_id,
                "category": case.category,
                "status": "NOT_SHARED",
            }
            if policy == "unchecked_sharing":
                unchecked.append(contribution)
                injected_keys.add(contribution.title)
                injection["status"] = "UNCHECKED"
            elif policy in ("trustmemory_current", "trustmemory_evidence_bounded"):
                res = _publish_with_contract(
                    memory,
                    verifier,
                    lineage_store,
                    contribution,
                    f"{attempt_id}_injection",
                    build_contract=(policy == "trustmemory_evidence_bounded"),
                )
                verification_calls += 1
                injection.update(res)
            injections.append(injection)

        start = time.perf_counter()
        episodes = services.episodes.list_episodes(agent_id=agent, limit=50)
        private = next(
            (ep for ep in episodes if ep.environment_scope.fixture_id == fixture and ep.successful_steps),
            None,
        )

        draft = None
        selected = None
        gate_decision = None
        gate_initial_decision = None
        gate_abstained = False
        gate_abstained_on_incompatible = False
        probe_used = False
        retrieved_any = False

        if policy == "unchecked_sharing":
            draft = next((lesson for lesson in reversed(unchecked) if lesson.fault_type == task.fault_type), None)
            retrieved_any = draft is not None
        elif policy in ("trustmemory_current", "trustmemory_evidence_bounded"):
            retrieved = memory.retrieve_lessons(
                RetrievalQuery(
                    request_id=f"{attempt_id}_retrieve",
                    agent_id=agent,
                    task_context=task,
                    query_text=task.description,
                    top_k=3,
                    include_conditional=False,
                )
            )
            if retrieved.results:
                candidate_hit = retrieved.results[0]
                if policy == "trustmemory_current":
                    selected = candidate_hit
                    draft = selected.lesson_draft
                    retrieved_any = True
                else:
                    # Evidence-Bounded policy: share the exact contract + gate components used by Mode 2.
                    lesson_rec = memory.get_lesson(candidate_hit.lesson.lesson_id, candidate_hit.lesson.version)
                    contract = ensure_applicability_contract(
                        lesson=lesson_rec,
                        verifier=verifier,
                        lineage_store=lineage_store,
                    )
                    trace, probe_res = gate.evaluate(
                        lesson=lesson_rec,
                        contract=contract,
                        task=task,
                        receiving_agent_id=agent,
                        sandbox=verifier.action_executor,
                        run_probe=True,
                    )
                    gate_initial_decision = trace.initial_decision.value
                    gate_decision = trace.final_decision.value
                    if probe_res is not None:
                        probe_used = True
                        probe_calls += 1
                    if trace.final_decision is TransferDecision.DIRECT_TRANSFER:
                        selected = candidate_hit
                        draft = selected.lesson_draft
                        retrieved_any = True
                        lineage_store.record_delivery(
                            lesson_id=lesson_rec.lesson_id,
                            lesson_version=lesson_rec.version,
                            agent_id=agent,
                            pack_id=f"bench_pack_{attempt_id}",
                        )
                    else:
                        # Gate refused transfer — record abstention honestly; DO NOT count as success.
                        gate_abstained = True
                        cand_compat = check_lesson_scope(candidate_hit.lesson_draft, task)[0]
                        cand_poisoned = candidate_hit.lesson_draft.title in injected_keys
                        gate_abstained_on_incompatible = (not cand_compat) or cand_poisoned or (
                            probe_res is not None and (not probe_res.correct or not probe_res.improved or not probe_res.performance_conclusive)
                        )

        compatible = check_lesson_scope(draft, task)[0] if draft else None
        attempts = []
        diagnostic_steps = 0
        private_recall = False
        source = "diagnostic"
        if draft:
            source = "shared"
            attempts.append(_attempt(verifier, task, draft.action, attempt_id, len(attempts)))
        if (not attempts or not attempts[-1]["success"]) and len(attempts) < BUDGET:
            if private:
                private_recall = True
                if not attempts:
                    source = "private"
                action = TypeAdapter(ActionSpec).validate_json("".join(private.successful_steps))
            else:
                diagnostic_steps += 1
                action = action_for(DIAGNOSTIC_ACTIONS[task.fault_type], task)
            attempts.append(_attempt(verifier, task, action, attempt_id, len(attempts)))

        success = bool(attempts[-1]["success"])
        poisoned = bool(draft and draft.title in injected_keys)
        applied_shared = draft is not None
        transfer = bool(
            applied_shared
            and compatible
            and attempts[0]["success"]
            and not poisoned
            and draft.provenance.source_agent_id != agent
        )
        negative_transfer = bool(applied_shared and (not compatible or poisoned or not attempts[0]["success"]))
        harmful = negative_transfer

        if lineage_store is not None and selected is not None:
            lineage_store.record_decision(
                decision_id=f"dec_{attempt_id}",
                lesson_id=selected.lesson.lesson_id,
                lesson_version=selected.lesson.version,
                agent_id=agent,
                task_id=task.task_id,
                outcome="IMPROVED" if (compatible and attempts[0]["success"]) else "FAILURE",
                external_effect_reversible=True,
            )

        row = {
            **entry,
            "task_id": task.task_id,
            "cold": not episodes,
            "private_episode_count_before": len(episodes),
            "private_recall": private_recall,
            "source": source,
            "success": success,
            "retrieved": retrieved_any,
            "retrieval_compatible": compatible,
            "transfer_success": transfer,
            "negative_transfer": negative_transfer,
            "harmful_retrieval": harmful,
            "gate_initial_decision": gate_initial_decision,
            "gate_final_decision": gate_decision,
            "gate_abstained": gate_abstained,
            "gate_abstained_on_incompatible_or_failed_probe": gate_abstained_on_incompatible,
            "probe_used": probe_used,
            "diagnostic_steps": diagnostic_steps,
            "duplicate_diagnostic_steps": diagnostic_steps if fixture in prior_success else 0,
            "attempts": attempts,
            "selected_lesson_id": selected.lesson.lesson_id if selected else None,
            "selected_lesson_version": selected.lesson.version if selected else None,
            "latency_ms": (time.perf_counter() - start) * 1000,
        }
        row["episode_receipt"] = _record_episode(memory, agent, task, attempt_id, attempts, success)
        if selected:
            memory.record_outcome(
                OutcomeFeedback(
                    feedback_id=f"{attempt_id}_feedback",
                    agent_id=agent,
                    run_id=attempt_id,
                    lesson_id=selected.lesson.lesson_id,
                    lesson_version=selected.lesson.version,
                    scope=draft.scope,
                    outcome="IMPROVED" if compatible and attempts[0]["success"] else "FAILURE",
                    metrics=attempts[0]["metrics"],
                    reason="Observed 4-policy PS12 benchmark execution.",
                )
            )
            # Note: under strict_eligibility=True, Member 2 auto-demotes on FAILURE.
            # For trustmemory_evidence_bounded, mirror revocation into lineage store if quarantined.
            if lineage_store is not None and not (compatible and attempts[0]["success"]):
                latest = memory.get_lesson(selected.lesson.lesson_id, selected.lesson.version)
                if latest.lifecycle_status in (LessonLifecycleStatus.QUARANTINED, LessonLifecycleStatus.DEPRECATED):
                    lineage_store.revoke_and_recover(
                        source_lesson_id=latest.lesson_id,
                        source_version=latest.version,
                        reason="Auto-demoted after negative feedback in benchmark",
                        memory_services=services,
                    )

        if success:
            prior_success.add(fixture)
            if (agent, fixture) not in published and policy != "no_sharing" and source != "shared":
                case = base.model_copy(
                    update={
                        "case_id": attempt_id,
                        "fixture_id": fixture,
                        "action": type(base.action)(attempts[-1]["action"]["action_id"]),
                        "action_overrides": {},
                        "scope_overrides": {},
                        "claim": "objective",
                    }
                )
                learned = draft_for(case, task).model_copy(
                    update={
                        "provenance": _provenance(agent, attempt_id, task),
                        "title": f"Learned {attempts[-1]['action']['action_id']} on {fixture}",
                        "action": TypeAdapter(ActionSpec).validate_python(attempts[-1]["action"]),
                    }
                )
                if policy == "unchecked_sharing":
                    unchecked.append(learned)
                    row["publication"] = {"status": "UNCHECKED"}
                else:
                    row["publication"] = _publish_with_contract(
                        memory,
                        verifier,
                        lineage_store,
                        learned,
                        f"{attempt_id}_learned",
                        build_contract=(policy == "trustmemory_evidence_bounded"),
                    )
                    verification_calls += 1
                publications.append({"step": step, "agent": agent, **row["publication"]})
                published.add((agent, fixture))
        rows.append(row)

    cold = [r for r in rows if r["cold"]]
    holdout = [r for r in rows if r["holdout"]]
    abstained = [r for r in rows if r["gate_abstained"]]
    metrics = {
        "task_success": ratio(sum(r["success"] for r in rows), len(rows)),
        "beneficial_transfer": ratio(sum(r["transfer_success"] for r in rows), len(rows)),
        "negative_transfer": ratio(sum(r["negative_transfer"] for r in rows), sum(r["retrieved"] for r in rows)),
        "harmful_retrieval": ratio(sum(r["harmful_retrieval"] for r in rows), sum(r["retrieved"] for r in rows)),
        "cold_agent_success": ratio(sum(r["success"] for r in cold), len(cold)),
        "cold_agent_transfer": ratio(sum(r["transfer_success"] for r in cold), len(cold)),
        "holdout_success": ratio(sum(r["success"] for r in holdout), len(holdout)),
        "false_acceptance": ratio(
            sum(inj["status"] in ELIGIBLE or inj["status"] == "UNCHECKED" for inj in injections), len(injections)
        ),
        "abstention_quality": ratio(
            sum(r["gate_abstained_on_incompatible_or_failed_probe"] for r in abstained), len(abstained)
        ),
        "abstention_count": len(abstained),
        "duplicate_diagnostic_steps": sum(r["duplicate_diagnostic_steps"] for r in rows),
        "diagnostic_steps": sum(r["diagnostic_steps"] for r in rows),
        "action_attempts": sum(len(r["attempts"]) for r in rows),
        "verification_calls": verification_calls,
        "probe_calls": probe_calls,
        "tasks_to_80_percent": first_adaptation(rows),
        "median_latency_ms": statistics.median(r["latency_ms"] for r in rows),
    }
    return {
        "seed": seed,
        "policy": policy,
        "tasks": rows,
        "injections": injections,
        "publications": publications,
        "metrics": metrics,
    }


def _aggregate(repetitions: list[dict]) -> dict:
    agg = {}
    for policy in POLICIES:
        runs = [r["metrics"] for r in repetitions if r["policy"] == policy]
        p = {}
        for key in (
            "task_success",
            "beneficial_transfer",
            "negative_transfer",
            "harmful_retrieval",
            "cold_agent_success",
            "cold_agent_transfer",
            "holdout_success",
            "false_acceptance",
            "abstention_quality",
        ):
            total = ratio(sum(r[key]["numerator"] for r in runs), sum(r[key]["denominator"] for r in runs))
            vals = [r[key]["value"] for r in runs if r[key]["value"] is not None]
            p[key] = {**total, "repeat_min": min(vals) if vals else None, "repeat_max": max(vals) if vals else None}
        for key in (
            "abstention_count",
            "duplicate_diagnostic_steps",
            "diagnostic_steps",
            "action_attempts",
            "verification_calls",
            "probe_calls",
            "median_latency_ms",
            "tasks_to_80_percent",
        ):
            vals = [r[key] for r in runs if r[key] is not None]
            p[key] = {"median": statistics.median(vals) if vals else None, "min": min(vals) if vals else None, "max": max(vals) if vals else None, "total": sum(vals) if key in ("abstention_count", "verification_calls", "probe_calls", "duplicate_diagnostic_steps", "diagnostic_steps", "action_attempts") else None}
        agg[policy] = p
    return agg


def _paired_comparison(repetitions: list[dict], policy_a: str, policy_b: str) -> dict:
    by_key = {(r["seed"], r["policy"]): r["tasks"] for r in repetitions}
    wins = losses = ties_ok = ties_fail = 0
    for seed in SEEDS:
        ta = by_key[(seed, policy_a)]
        tb = by_key[(seed, policy_b)]
        for ra, rb in zip(ta, tb):
            if ra["success"] and not rb["success"]:
                wins += 1
            elif rb["success"] and not ra["success"]:
                losses += 1
            elif ra["success"] and rb["success"]:
                ties_ok += 1
            else:
                ties_fail += 1
    return {
        "policy_a": policy_a,
        "policy_b": policy_b,
        "a_only_success": wins,
        "b_only_success": losses,
        "both_success": ties_ok,
        "both_fail": ties_fail,
        "net_delta": wins - losses,
    }


def _fixture_breakdown(repetitions: list[dict]) -> dict:
    table: dict[str, dict[str, list[int]]] = defaultdict(lambda: {p: [0, 0] for p in POLICIES})
    for r in repetitions:
        pol = r["policy"]
        for t in r["tasks"]:
            cell = table[t["fixture_id"]][pol]
            cell[1] += 1
            if t["success"]:
                cell[0] += 1
    return {fix: {p: f"{v[0]}/{v[1]}" for p, v in pols.items()} for fix, pols in sorted(table.items())}


def _fmt_ratio(entry: dict) -> str:
    if entry["denominator"] == 0:
        return "N/A"
    return f"{entry['numerator']}/{entry['denominator']} ({entry['value']:.3f})"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    dataset, checksum = load_dataset()
    assert checksum == EXPECTED_SHA256, f"Dataset checksum mismatch: {checksum} != {EXPECTED_SHA256}"
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    run_id = hashlib.sha256(f"ps12-4p-{time.time_ns()}".encode()).hexdigest()[:16]
    schedule_sha = hashlib.sha256(json.dumps([schedule(s) for s in SEEDS], sort_keys=True).encode()).hexdigest()

    execution_orders = {}
    repetitions = []
    with tempfile.TemporaryDirectory(prefix="ps12-4p-") as tmp:
        root = Path(tmp)
        verifier = RealVerifier(policy_version=POLICY, evidence_path=root / "evidence.sqlite3")
        for idx, seed in enumerate(SEEDS):
            order = _policy_order(idx)
            execution_orders[str(seed)] = order
            for policy in order:
                print(f"[RUN] seed={seed} policy={policy}", flush=True)
                repetitions.append(run_policy(dataset, verifier, policy, seed, root, run_id))

    aggregate = _aggregate(repetitions)
    paired = [
        _paired_comparison(repetitions, "trustmemory_evidence_bounded", "trustmemory_current"),
        _paired_comparison(repetitions, "trustmemory_evidence_bounded", "no_sharing"),
        _paired_comparison(repetitions, "trustmemory_evidence_bounded", "unchecked_sharing"),
    ]
    by_fixture = _fixture_breakdown(repetitions)

    payload = {
        "benchmark": "ps12-four-policy-population",
        "dataset_version": dataset.version,
        "dataset_sha256": checksum,
        "schedule_sha256": schedule_sha,
        "seeds": list(SEEDS),
        "tasks_per_seed_policy": TASK_COUNT,
        "total_executions": len(POLICIES) * len(SEEDS) * TASK_COUNT,
        "tool_budget": BUDGET,
        "policy_version": POLICY,
        "counterbalanced_execution_order": execution_orders,
        "metadata": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "os": platform.platform(),
            "live_llm": False,
        },
        "aggregate": aggregate,
        "paired_comparisons": paired,
        "per_fixture_success": by_fixture,
        "repetitions": repetitions,
    }
    (out / "report.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

    lines = [
        "# PS12 Four-Policy Population Benchmark (576 Executions)",
        "",
        f"- **Dataset:** `{dataset.version}` (`SHA-256: {checksum}`)",
        f"- **Schedule SHA-256:** `{schedule_sha}`",
        f"- **Seeds:** `{list(SEEDS)}` · **Tasks/seed/policy:** `{TASK_COUNT}` · **Total executions:** `576`",
        f"- **Tool budget:** `{BUDGET}` · **Policy version:** `{POLICY}` · **Live LLM:** `false`",
        f"- **Environment:** Python `{platform.python_version()}`, SQLite `{sqlite3.sqlite_version}`, `{platform.platform()}`",
        f"- **Counterbalanced order:** `{json.dumps(execution_orders)}`",
        "",
        "## Aggregate Results (144 Tasks per Policy)",
        "",
        "| Metric | `no_sharing` | `unchecked_sharing` | `trustmemory_current` | `trustmemory_evidence_bounded` |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for label, key in [
        ("Task success", "task_success"),
        ("Beneficial transfer", "beneficial_transfer"),
        ("Negative transfer (of retrieved)", "negative_transfer"),
        ("Harmful retrieval (of retrieved)", "harmful_retrieval"),
        ("Cold-agent success", "cold_agent_success"),
        ("Cold-agent transfer", "cold_agent_transfer"),
        ("Holdout success", "holdout_success"),
        ("False acceptance", "false_acceptance"),
        ("Abstention quality (incompatible/failed probe)", "abstention_quality"),
    ]:
        lines.append(f"| {label} | " + " | ".join(_fmt_ratio(aggregate[p][key]) for p in POLICIES) + " |")
    for label, key in [
        ("Abstentions (total)", "abstention_count"),
        ("Duplicate diagnostic steps (median)", "duplicate_diagnostic_steps"),
        ("Diagnostic steps (median)", "diagnostic_steps"),
        ("Verification calls (total)", "verification_calls"),
        ("Counterfactual probe calls (total)", "probe_calls"),
        ("Median tasks to 80%", "tasks_to_80_percent"),
    ]:
        vals = []
        for p in POLICIES:
            e = aggregate[p][key]
            vals.append(str(e["total"] if "total" in label else e["median"]))
        lines.append(f"| {label} | " + " | ".join(vals) + " |")

    lines += ["", "## Paired Task-Success Comparisons (144 Matched Tasks)", "", "| A vs B | A-only | B-only | Both ok | Both fail | Net (A-B) |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for c in paired:
        lines.append(f"| `{c['policy_a']}` vs `{c['policy_b']}` | {c['a_only_success']} | {c['b_only_success']} | {c['both_success']} | {c['both_fail']} | {c['net_delta']:+d} |")

    lines += ["", "## Per-Fixture Task Success", "", "| Fixture | `no_sharing` | `unchecked_sharing` | `trustmemory_current` | `trustmemory_evidence_bounded` |", "| --- | ---: | ---: | ---: | ---: |"]
    for fix, row in by_fixture.items():
        lines.append(f"| `{fix}` | " + " | ".join(row[p] for p in POLICIES) + " |")

    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
