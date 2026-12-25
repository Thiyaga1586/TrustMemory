"""Atomic, durable benchmark exports."""

from __future__ import annotations

import csv
import json
import os
import tempfile
from pathlib import Path


def _markdown(report: dict) -> str:
    verification = report["verification"]
    lines = [
        f"# PS12 benchmark {report['run_id']}",
        "",
        f"Dataset: {report['dataset_version']}",
        f"SHA-256: `{report['dataset_sha256']}`",
        "",
        "## Verification",
        "",
        "| Split | Accuracy | Decision coverage | Precision | Recall | F1 | False acceptance |",
        "|---|---|---|---|---|---|---|",
    ]

    def fmt(metric):
        return (
            f"{metric['numerator']}/{metric['denominator']} ({metric['value']:.3f})"
            if metric["value"] is not None
            else "N/A (0 denominator)"
        )

    for split in ["overall", "development", "holdout"]:
        metric = verification[split]
        lines.append(
            "| "
            + " | ".join(
                [split]
                + [
                    fmt(metric[key])
                    for key in [
                        "accuracy",
                        "decision_coverage",
                        "precision",
                        "recall",
                        "f1",
                        "false_acceptance",
                    ]
                ]
            )
            + " |"
        )
    lines += [
        "",
        "### Claim classification",
        "",
        "| Verdict | Precision | Recall | F1 |",
        "|---|---|---|---|",
    ]
    for verdict, metric in verification["claim_classification"]["per_verdict"].items():
        lines.append(
            "| " + " | ".join([verdict] + [fmt(metric[k]) for k in ("precision", "recall", "f1")]) + " |"
        )
    latency = verification["latency_ms"]
    lines += [
        "",
        f"Service errors: {verification['service_errors']}. End-to-end accuracy counts these as unsuccessful; decision metrics exclude them.",
        f"Verification pipeline latency: median {latency['median']:.2f} ms, p95 {latency['p95_nearest_rank']:.2f} ms over {latency['sample_count']} cases.",
        "",
        "### Contradictory contributions",
        "",
        "| Pair | Cases | Observed statuses | Expected resolution achieved |",
        "|---|---|---|---|",
    ]
    for pair, result in verification["contradictory_pairs"].items():
        lines.append(
            f"| {pair} | {', '.join(result['case_ids'])} | {', '.join(result['statuses'])} | {result['correct_resolution']} |"
        )
    lines += [
        "",
        "## Agent population",
        "",
        "| Policy | Success | Transfer | Harmful retrieval | Duplicate work | Tasks to 80% |",
        "|---|---|---|---|---|---|",
    ]
    for regime, metric in report["population"]["metrics"].items():
        lines.append(
            "| "
            + " | ".join(
                [regime]
                + [
                    fmt(metric[key])
                    for key in ["task_success", "knowledge_transfer", "harmful_retrieval", "duplicate_work"]
                ]
                + [str(metric["tasks_to_80_percent"] or "Not reached")]
            )
            + " |"
        )
    lines += [
        "",
        "| Policy | Diagnostic steps | Action attempts | Hit@3 | MRR@3 | False acceptance |",
        "|---|---|---|---|---|---|",
    ]
    for regime, metric in report["population"]["metrics"].items():
        mrr = "N/A" if metric["mrr_at_3"] is None else f"{metric['mrr_at_3']:.3f}"
        lines.append(
            f"| {regime} | {metric['diagnostic_steps']} | {metric['action_attempts']} | {fmt(metric['retrieval_hit_at_3'])} | {mrr} | {fmt(metric['false_acceptance'])} |"
        )
    expanded = report.get("expanded_population")
    if expanded:
        lines.extend(
            [
                "",
                "## Repeated population experiment",
                "",
                f"Seeds: {expanded['seeds']}. {expanded['tasks_per_repeat']} tasks per policy per seed.",
                "",
                "| Policy | Task success | Transfer | Cold-agent transfer | Holdout success | Harmful retrieval |",
                "|---|---|---|---|---|---|",
            ]
        )
        for policy, metrics in expanded["metrics"].items():
            lines.append(
                "| "
                + " | ".join(
                    [policy]
                    + [
                        fmt(metrics[key])
                        for key in (
                            "task_success",
                            "knowledge_transfer",
                            "cold_agent_transfer",
                            "holdout_success",
                            "harmful_retrieval",
                        )
                    ]
                )
                + " |"
            )
        lines.extend(
            [
                "",
                "| Policy | Median diagnostic steps | Median attempts | Median duplicate steps | Median tasks to 80% | Cold success | False acceptance |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        for policy, metrics in expanded["metrics"].items():

            def spread(key, metrics=metrics):
                value = metrics[key]
                return (
                    f"{value['median']} ({value['min']}–{value['max']})"
                    if value["median"] is not None
                    else "Not reached"
                )

            lines.append(
                "| "
                + " | ".join(
                    [
                        policy,
                        spread("diagnostic_steps"),
                        spread("action_attempts"),
                        spread("duplicate_diagnostic_steps"),
                        spread("tasks_to_80_percent"),
                        fmt(metrics["cold_agent_success"]),
                        fmt(metrics["false_acceptance"]),
                    ]
                )
                + " |"
            )
        lines.append("Median values include the observed minimum–maximum across the seeded repeats.")
        lines.extend(
            ["", "### Population experiment limitations", ""]
            + [f"- {item}" for item in expanded["limitations"]]
        )
    lines += [
        "",
        "## Configuration",
        "",
        "```json",
        json.dumps(report["config"], indent=2),
        "```",
        "",
        "## Limitations",
        "",
    ]
    lines += [f"- {item}" for item in report["limitations"]]
    return "\n".join(lines) + "\n"


def export_report(report: dict, out: Path) -> None:
    """Publish a completed directory atomically after all export files are written."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".benchmark-", dir=out.parent) as staging:
        pending = Path(staging) / "completed"
        pending.mkdir()
        (pending / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        aggregate = {
            **report,
            "verification": {k: v for k, v in report["verification"].items() if k != "cases"},
            "population": {k: v for k, v in report["population"].items() if k != "cases"},
        }
        if report.get("expanded_population"):
            aggregate["expanded_population"] = {
                k: v for k, v in report["expanded_population"].items() if k != "repetitions"
            }
            with (pending / "expanded_population.csv").open("w", newline="") as f:
                columns = [
                    "seed",
                    "regime",
                    "step",
                    "agent",
                    "fixture_id",
                    "cold",
                    "private_episode_count_before",
                    "source",
                    "success",
                    "transfer_success",
                    "harmful_retrieval",
                    "diagnostic_steps",
                    "duplicate_diagnostic_steps",
                    "latency_ms",
                ]
                writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
                writer.writeheader()
                for repeat in report["expanded_population"]["repetitions"]:
                    writer.writerows(
                        dict(row, seed=repeat["seed"], regime=repeat["regime"]) for row in repeat["tasks"]
                    )
        (pending / "aggregate.json").write_text(json.dumps(aggregate, indent=2, allow_nan=False) + "\n")
        (pending / "report.md").write_text(_markdown(report))
        with (pending / "verification.csv").open("w", newline="") as f:
            columns = [
                "case_id",
                "category",
                "split",
                "expected_admission",
                "expected_claim_verdict",
                "observed_claim_verdict",
                "fixture_id",
                "declared_action",
                "admitted",
                "status",
                "verification_id",
                "latency_ms",
                "error",
            ]
            writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(
                dict(
                    row,
                    observed_claim_verdict=row["claim_assessments"][0]["verdict"]
                    if row["claim_assessments"]
                    else "NO_ASSESSMENT",
                )
                for row in report["verification"]["cases"]
            )
        with (pending / "population.csv").open("w", newline="") as f:
            columns = [
                "regime",
                "case_id",
                "task_id",
                "success",
                "retrieved",
                "retrieval_compatible",
                "harmful_retrieval",
                "transfer_success",
                "diagnostic_steps",
                "duplicate_diagnostic_steps",
                "relevant_rank",
                "retrieved_title",
            ]
            writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            for regime, rows in report["population"]["cases"].items():
                writer.writerows(dict(row, regime=regime) for row in rows)
        os.rename(pending, out)
