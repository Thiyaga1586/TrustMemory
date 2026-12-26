"""One-command fresh zero-episode live Groq Mode 2 experiment runner (port 18021).

Prerequisite (run locally by developer — never share your API key):

    $env:MEMORY_DB_PATH = "data/memory/final_cold_mode2_18021.sqlite3"
    .\\.venv\\Scripts\\python.exe scripts/launch_groq.py --port 18021

Then run:

    .\\.venv\\Scripts\\python.exe scripts/run_final_cold_groq_mode2.py
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def _req(base: str, method: str, path: str, body=None, timeout: int = 120):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    r = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _task(fixture_id: str, task_id: str, workload: str):
    return {
        "task_id": task_id,
        "description": f"Optimize slow orders lookup query on customer_id ({fixture_id}).",
        "fault_type": "SLOW_QUERY",
        "database_engine": "SQLITE",
        "database_version": sqlite3.sqlite_version,
        "workload_profile": workload,
        "fixture_id": fixture_id,
        "query_template_id": "query_template_orders_lookup",
        "table_ids": ["orders"],
        "row_count_band": "MEDIUM",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:18021")
    parser.add_argument("--output", type=Path, default=Path("data/evaluation/final-live-groq-evidence-bounded"))
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()

    h_code, health = _req(base, "GET", "/health", timeout=10)
    d_code, deps = _req(base, "GET", "/api/v1/dependencies", timeout=10)
    assert h_code == 200 and d_code == 200, "Server not reachable on " + base
    assert deps.get("simulated") is False, "Live dependencies required (is_simulated must be false)"

    # Verify fresh zero-episode DB state directly from Memory API persistence.
    _, alpha_eps = _req(base, "GET", "/api/v1/memory/episodes?agent_id=agent_alpha&limit=20", timeout=10)
    _, beta_eps = _req(base, "GET", "/api/v1/memory/episodes?agent_id=agent_beta&limit=20", timeout=10)
    _, pre_lessons = _req(base, "GET", "/api/v1/memory/lessons?limit=20", timeout=10)
    alpha_count = alpha_eps.get("count", len(alpha_eps.get("episodes", [])))
    beta_count = beta_eps.get("count", len(beta_eps.get("episodes", [])))
    lesson_count = pre_lessons.get("count", len(pre_lessons.get("lessons", [])))
    assert alpha_count == 0 and beta_count == 0 and lesson_count == 0, (
        f"Expected fresh DB (0/0/0), got alpha_eps={alpha_count}, beta_eps={beta_count}, lessons={lesson_count}"
    )

    # Experiment A1 — Cold Alpha discovers, verifies & persists applicability contract.
    a1_code, a1 = _req(base, "POST", "/api/v1/modes/solve-and-verify", {
        "request_id": f"final_alpha_{run_id}",
        "task": _task("fixture_sqlite_orders_v1", f"alpha_task_{run_id}", "READ_HEAVY"),
        "agent_id": "agent_alpha",
        "execution_policy": {"publish_candidate": True, "request_verification": True},
    })
    alpha_lesson = (a1.get("candidate") or {}).get("lesson_id")
    alpha_version = (a1.get("candidate") or {}).get("version")
    _, contract = _req(base, "GET", f"/api/v1/transfer/contracts/{alpha_lesson}?version={alpha_version}", timeout=10) if alpha_lesson else (404, {})

    # Re-verify Beta STILL has 0 private episodes immediately before its first run.
    _, beta_eps_pre = _req(base, "GET", "/api/v1/memory/episodes?agent_id=agent_beta&limit=20", timeout=10)
    beta_pre_count = beta_eps_pre.get("count", len(beta_eps_pre.get("episodes", [])))
    assert beta_pre_count == 0, f"Beta must start with 0 private episodes, got {beta_pre_count}"

    # Experiment A2 — Cold Beta receives exact Alpha lesson through Mode 2 gate.
    a2_code, a2 = _req(base, "POST", "/api/v1/modes/solve-and-verify", {
        "request_id": f"final_beta_pos_{run_id}",
        "task": _task("fixture_sqlite_orders_v1", f"beta_pos_{run_id}", "READ_HEAVY"),
        "agent_id": "agent_beta",
        "execution_policy": {"publish_candidate": False, "request_verification": False},
    })

    # Experiment B — Write-heavy near-match (must ABSTAIN; zero rejected content delivered).
    b_code, b_body = _req(base, "POST", "/api/v1/modes/solve-and-verify", {
        "request_id": f"final_beta_wh_{run_id}",
        "task": _task("fixture_sqlite_write_v1", f"beta_wh_{run_id}", "WRITE_HEAVY"),
        "agent_id": "agent_beta",
        "execution_policy": {"publish_candidate": False, "request_verification": False},
    })

    # Experiment C — Near-boundary holdout (PROBE_REQUIRED -> isolated SQLite probe).
    c_code, c_body = _req(base, "POST", "/api/v1/modes/solve-and-verify", {
        "request_id": f"final_beta_hold_{run_id}",
        "task": _task("fixture_sqlite_orders_holdout_v1", f"beta_hold_{run_id}", "READ_HEAVY"),
        "agent_id": "agent_beta",
        "execution_policy": {"publish_candidate": False, "request_verification": False},
    })

    _, post_contract = _req(base, "GET", f"/api/v1/transfer/contracts/{alpha_lesson}?version={alpha_version}", timeout=10) if alpha_lesson else (404, {})
    _, lineage = _req(base, "GET", f"/api/v1/transfer/lineage/{alpha_lesson}", timeout=10) if alpha_lesson else (404, {})
    _, decisions = _req(base, "GET", "/api/v1/transfer/decisions?limit=20", timeout=10)

    summary = {
        "run_id": run_id,
        "git_sha": sha,
        "base_url": base,
        "health": health,
        "dependencies_simulated": deps.get("simulated"),
        "initial_counts": {"alpha_episodes": alpha_count, "beta_episodes": beta_count, "lessons": lesson_count},
        "beta_episodes_before_first_run": beta_pre_count,
        "alpha_lesson_id": alpha_lesson,
        "alpha_lesson_version": alpha_version,
        "alpha_lifecycle_status": a1.get("lifecycle_status"),
        "alpha_model": (a1.get("agent_run") or {}).get("model_metadata"),
        "beta_pos_model": (a2.get("agent_run") or {}).get("model_metadata"),
        "beta_pos_applied_lesson": a2.get("applied_lesson"),
        "beta_pos_feedback": a2.get("outcome_feedback"),
        "beta_pos_limitations": a2.get("limitations"),
        "beta_wh_retrieved_count": (b_body.get("memory_usage") or {}).get("retrieved_count"),
        "beta_wh_applied_lesson": b_body.get("applied_lesson"),
        "beta_wh_limitations": b_body.get("limitations"),
        "beta_wh_tool_actions": [x.get("action_id") for x in (b_body.get("agent_run") or {}).get("action_requests", [])],
        "beta_hold_retrieved_count": (c_body.get("memory_usage") or {}).get("retrieved_count"),
        "beta_hold_limitations": c_body.get("limitations"),
        "contract_unchanged_after_probe": json.dumps(contract, sort_keys=True) == json.dumps(post_contract, sort_keys=True),
        "lineage": lineage,
        "decisions": decisions,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (out / "raw_redacted.json").write_text(
        json.dumps({"alpha": a1, "beta_pos": a2, "beta_wh": b_body, "beta_hold": c_body, "contract": contract}, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
