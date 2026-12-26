"""Independence-aware evidence assessment preventing echo amplification.

Multiple agents repeating the same source reasoning or referencing the same
underlying evidence record count as ONE lineage root, never as independent
confirmation. LLM agreement alone can never satisfy independent verification.
"""

from __future__ import annotations

from typing import Any

from backend.app.transfer.contracts import IndependenceAssessment


def assess_evidence_independence(
    claim_key: str,
    reports: list[dict[str, Any]],
) -> IndependenceAssessment:
    """Assess whether ``reports`` provide genuinely independent evidence.

    Each entry in ``reports`` may carry:
    - ``agent_id`` (str)
    - ``lineage_root`` (str) — original source run/claim identity
    - ``evidence_id`` (str | None) — distinct underlying evidence artifact
    - ``evidence_type`` (str) — e.g. ``SANDBOX_RUN``, ``LLM_OPINION``, ``COPIED_CLAIM``
    - ``is_simulated`` (bool)
    - ``copied_from`` (str | None) — non-null if echoed from another report
    """
    unique_lineages: set[str] = set()
    unique_agents: set[str] = set()
    independent_runs: set[str] = set()
    copied = 0
    llm_only = 0

    for item in reports:
        agent = str(item.get("agent_id") or "unknown")
        lineage = str(item.get("lineage_root") or item.get("source_run_id") or "unknown")
        ev_type = str(item.get("evidence_type") or "LLM_OPINION").upper()
        ev_id = item.get("evidence_id")
        is_sim = bool(item.get("is_simulated", False))
        is_copy = bool(item.get("copied_from")) or ev_type in ("COPIED_CLAIM", "ECHO")

        unique_agents.add(agent)
        if is_copy:
            copied += 1
            unique_lineages.add(lineage)
            continue

        unique_lineages.add(lineage)
        if ev_type == "SANDBOX_RUN" and not is_sim and ev_id:
            independent_runs.add(f"{lineage}:{ev_id}")
        else:
            llm_only += 1

    # Independent corroboration requires at least one real non-simulated sandbox run
    # (and for multi-source corroboration, distinct lineage roots).
    has_distinct_runs = len(independent_runs) >= 1
    corroborated = has_distinct_runs and (
        len(unique_lineages) >= 2 if len(reports) >= 2 and copied == 0 and llm_only == 0 else has_distinct_runs
    )
    if not independent_runs:
        rationale = (
            f"No independent non-simulated SANDBOX_RUN evidence exists "
            f"({len(unique_agents)} agents, {copied} copied/echo, {llm_only} LLM-only). "
            "Agent agreement cannot replace independent verification."
        )
        corroborated = False
    elif len(unique_lineages) == 1 and len(reports) > 1:
        rationale = (
            f"{len(reports)} reports collapse to 1 source lineage root "
            f"({sorted(unique_lineages)[0]}); echoed copies do not count as independent corroboration."
        )
    else:
        rationale = (
            f"{len(independent_runs)} independent sandbox evidence artifact(s) across "
            f"{len(unique_lineages)} source lineage root(s)."
        )

    return IndependenceAssessment(
        claim_key=claim_key,
        total_reports=len(reports),
        unique_source_lineages=len(unique_lineages),
        unique_agents=len(unique_agents),
        independent_sandbox_runs=len(independent_runs),
        copied_or_echo_reports=copied,
        llm_only_opinions=llm_only,
        is_independently_corroborated=corroborated,
        lineage_roots=sorted(unique_lineages),
        rationale=rationale,
    )


__all__ = ["assess_evidence_independence"]
