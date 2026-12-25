"""Exercise the frozen dataset, real experiments, metrics and persisted exports."""

from __future__ import annotations

import csv
import json

import pytest
from fastapi.testclient import TestClient

from backend.app.evaluation.dataset import CATEGORY_COUNTS, draft_for, load_dataset, task_for
from backend.app.evaluation.runner import claim_classification, classification, first_adaptation, ratio
from backend.app.evaluation.service import execute_benchmark, run_id_for
from backend.app.verification.evidence import EvidenceStore


def test_frozen_dataset_and_cases():
    from collections import Counter

    dataset, checksum = load_dataset()
    assert len(checksum) == 64
    assert Counter(c.category for c in dataset.cases) == CATEGORY_COUNTS
    assert {c.split for c in dataset.cases} == {"development", "holdout"}
    for case in dataset.cases:
        task = task_for(case)
        if case.expected_claim_verdict is None:
            with pytest.raises(ValueError):
                draft_for(case, task)
        else:
            draft = draft_for(case, task)
            assert draft.action.fixture_id == task.fixture_id
            assert case.rationale


def test_metrics_zero_denominator_and_missed_claim():
    assert ratio(0, 0)["value"] is None
    assert classification([])["recall"]["value"] is None
    result = classification(
        [
            {"expected_admission": "ADMIT", "admitted": False},
            {"expected_admission": "BLOCK", "admitted": True},
        ]
    )
    assert result["confusion_matrix"] == {"tp": 0, "fn": 1, "fp": 1, "tn": 0}
    assert result["false_acceptance"]["value"] == 1
    failed = classification([{"expected_admission": "BLOCK", "admitted": False, "status": "SERVICE_ERROR"}])
    assert failed["accuracy"]["value"] == 0
    assert failed["decision_coverage"]["value"] == 0
    assert failed["false_acceptance"]["value"] is None
    claims = claim_classification([{"expected_claim_verdict": "SUPPORTED", "claim_assessments": []}])
    assert claims["confusion_matrix"]["SUPPORTED"]["NO_ASSESSMENT"] == 1
    assert claims["accuracy"]["value"] == 0
    assert first_adaptation([{"success": True}] * 4) is None
    assert first_adaptation([{"success": False}] + [{"success": True}] * 4) == 5


@pytest.fixture(scope="module")
def completed_benchmark(tmp_path_factory):
    root = tmp_path_factory.mktemp("evaluation")
    run_id = run_id_for("regression-v1")
    from concurrent.futures import ThreadPoolExecutor

    # Concurrent initial callers must get one actual run and the same persisted report.
    with ThreadPoolExecutor(max_workers=2) as workers:
        reports = list(workers.map(lambda _: execute_benchmark(root, run_id), range(2)))
    assert reports[0] == reports[1]
    return root, run_id, reports[0]


def test_real_benchmark_and_exports(completed_benchmark):
    root, run_id, report = completed_benchmark
    cases = report["verification"]["cases"]
    assert len(cases) == 40
    assert len({r["case_id"] for r in cases}) == 40
    assert report["verification"]["service_errors"] == 0
    assert report["verification"]["overall"]["false_acceptance"]["numerator"] == 0
    assert report["verification"]["overall"]["false_acceptance"]["denominator"] == 26
    assert report["verification"]["claim_classification"]["accuracy"]["denominator"] == 39
    assert report["verification"]["overall"]["decision_coverage"]["value"] == 1
    assert len(report["verification"]["contradictory_pairs"]) == 4
    assert not any(pair["both_admitted"] for pair in report["verification"]["contradictory_pairs"].values())
    for regime, rows in report["population"]["cases"].items():
        assert len(rows) == 40
        assert [row["case_id"] for row in rows] == [row["case_id"] for row in cases]
        assert all(1 <= len(row["attempts"]) <= 2 for row in rows)
        assert report["population"]["metrics"][regime]["task_success"]["denominator"] == 40
    assert report["population"]["metrics"]["no_sharing"]["knowledge_transfer"]["numerator"] == 0
    assert report["population"]["metrics"]["trustmemory"]["knowledge_transfer"]["numerator"] > 0
    assert (
        report["population"]["metrics"]["trustmemory"]["harmful_retrieval"]["numerator"]
        < report["population"]["metrics"]["unchecked_sharing"]["harmful_retrieval"]["numerator"]
    )
    assert all(
        row["outcome_receipt"]["recorded"]
        for row in report["population"]["cases"]["trustmemory"]
        if row["selected_lesson_id"]
    )
    store = EvidenceStore(root / "evidence" / f"{run_id}.sqlite3")
    for case in cases:
        for assessment in case["claim_assessments"]:
            for evidence_id in assessment["evidence_ids"]:
                assert store.get_evidence(evidence_id) is not None
    out = root / run_id
    for filename, count in [
        ("verification.csv", 40),
        ("population.csv", 120),
        ("expanded_population.csv", 432),
    ]:
        with (out / filename).open() as f:
            assert len(list(csv.DictReader(f))) == count
    assert json.loads((out / "report.json").read_text()) == report
    assert "cases" not in json.loads((out / "aggregate.json").read_text())["verification"]
    assert "repetitions" not in json.loads((out / "aggregate.json").read_text())["expanded_population"]
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=3) as workers:
        replays = list(workers.map(lambda _: execute_benchmark(root, run_id), range(3)))
    assert replays == [report] * 3
    with pytest.raises(ValueError, match="different policy"):
        execute_benchmark(root, run_id, "different-policy")
    with pytest.raises(ValueError, match="Unsupported verification policy"):
        execute_benchmark(root, run_id_for("invalid-policy"), "different-policy")


def test_persisted_http_reports(completed_benchmark, monkeypatch):
    from backend.app.main import create_app

    root, run_id, report = completed_benchmark
    monkeypatch.setenv("TRUSTMEMORY_EVALUATION_PATH", str(root))
    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "disabled")
    with TestClient(create_app()) as client:
        path = "/api/v1/evaluation"
        assert client.get(path + "/dataset").status_code == 200
        history = client.get(path + "/runs").json()["runs"]
        assert history[0]["run_id"] == run_id and history[0]["expanded"]
        response = client.get(path + "/" + run_id)
        assert response.status_code == 200
        assert response.json() == report
        assert client.get(path + "/" + run_id + "/export/report.md").status_code == 200
        assert client.get(path + "/" + run_id + "/export/expanded_population.csv").status_code == 200
        assert client.get(path + "/" + run_id + "/export/unknown").status_code == 422
        assert client.get(path + "/invalid").status_code == 422
        assert client.get(path + "/benchmark_" + "0" * 32).status_code == 404
        evidence_id = next(
            e
            for case in report["verification"]["cases"]
            for claim in case["claim_assessments"]
            for e in claim["evidence_ids"]
        )
        assert client.get(path + "/" + run_id + "/evidence/" + evidence_id).status_code == 200
        assert client.get(path + "/" + run_id + "/evidence/unknown").status_code == 404
        response = client.post(path + "/run", json={"idempotency_key": "regression-v1"})
        assert response.status_code == 200
        assert response.json() == report


def test_benchmark_authorization(monkeypatch):
    from backend.app.main import create_app

    monkeypatch.setenv("MEMORY_API_AUTH_MODE", "required")
    key = "a" * 32
    monkeypatch.setenv(
        "MEMORY_API_KEYS",
        json.dumps(
            [{"principal": "agent_alpha", "roles": ["agent"], "agent_id": "agent_alpha", "token": key}]
        ),
    )
    with TestClient(create_app()) as client:
        path = "/api/v1/evaluation"
        assert client.get(path + "/dataset").status_code == 401
        assert client.get(path + "/dataset", headers={"X-API-Key": key}).status_code == 200
        assert client.post(path + "/run", json={}, headers={"X-API-Key": key}).status_code == 403


def test_longitudinal_schedule_reproducibility():
    from backend.app.evaluation.longitudinal import JOIN_POINTS, SEEDS, TASK_COUNT, schedule

    for seed in SEEDS:
        tasks = schedule(seed)
        assert tasks == schedule(seed)
        assert len(tasks) == TASK_COUNT
        for agent, joined in JOIN_POINTS.items():
            assert next(r["step"] for r in tasks if r["agent"] == agent) == joined
        assert not any(r["holdout"] for r in tasks[:12])
        assert any(r["holdout"] for r in tasks[12:])
    assert schedule(SEEDS[0]) != schedule(SEEDS[1])


def test_expanded_population_uses_matched_histories(completed_benchmark):
    from backend.app.evaluation.longitudinal import JOIN_POINTS, SEEDS, TASK_COUNT, schedule

    root, _, report = completed_benchmark
    expanded = report["expanded_population"]
    import sqlite3
    from contextlib import closing

    databases = sorted((root / expanded["memory_archive"]).glob("*.sqlite3"))
    assert len(databases) == 9
    for database in databases:
        with closing(sqlite3.connect(database)) as db:
            assert db.execute("SELECT COUNT(*) FROM episodes").fetchone()[0] == TASK_COUNT
    repetitions = expanded["repetitions"]
    assert len(repetitions) == 9
    for repeat in repetitions:
        rows = repeat["tasks"]
        assert len(rows) == TASK_COUNT
        assert [(r["step"], r["fixture_id"], r["agent"]) for r in rows] == [
            (r["step"], r["fixture_id"], r["agent"]) for r in schedule(repeat["seed"])
        ]
        assert all(row["episode_receipt"]["recorded"] for row in rows)
        assert all(1 <= len(row["attempts"]) <= 2 for row in rows)
        assert sum(row["cold"] for row in rows) == len(JOIN_POINTS)
        for agent, details in repeat["agents"].items():
            assert details["private_episodes_at_join"] == 0
            assert details["join_at_task"] == JOIN_POINTS[agent] + 1
            assert len(details["learning_curve"]) == details["tasks"]
        assert len(repeat["injections"]) == 4
        if repeat["regime"] == "no_sharing":
            assert not any(row["retrieved"] for row in rows)
            assert repeat["metrics"]["private_recalls"] > 0
        elif repeat["regime"] == "trustmemory":
            assert all(
                injection["status"] not in {"VERIFIED", "CONDITIONAL"} for injection in repeat["injections"]
            )
            assert all(not row["retrieved"] or row["retrieval_compatible"] for row in rows)
    for metrics in expanded["metrics"].values():
        assert metrics["task_success"]["denominator"] == len(SEEDS) * TASK_COUNT
        assert metrics["cold_agent_success"]["denominator"] == len(SEEDS) * len(JOIN_POINTS)
        assert 0 <= metrics["task_success"]["repeat_min"] <= metrics["task_success"]["repeat_max"] <= 1
