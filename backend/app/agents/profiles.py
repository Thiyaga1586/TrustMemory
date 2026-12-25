"""Built-in specialist agent profiles (Alpha, Beta, Gamma)."""

from __future__ import annotations

from datetime import datetime, timezone

from backend.app.contracts.agents import AgentProfile, MemoryPolicy
from backend.app.contracts.enums import ActionName, AgentRole

#: Deterministic creation timestamp so profiles are reproducible across restarts/tests.
PROFILE_CREATED_AT = datetime(2026, 12, 24, 10, 0, 0, tzinfo=timezone.utc)

_ALL_ACTIONS = [
    ActionName.CREATE_INDEX,
    ActionName.ANALYZE_TABLE,
    ActionName.RETRY_WITH_BACKOFF,
    ActionName.CACHE_READ_QUERY,
]


def build_alpha_profile() -> AgentProfile:
    """Agent Alpha - Database Diagnostics Specialist."""
    return AgentProfile(
        agent_id="agent_alpha",
        name="Alpha",
        role=AgentRole.DATABASE_DIAGNOSTICS,
        description=(
            "Database diagnostics specialist. Diagnoses the fault, proposes one allow-listed "
            "remediation, evaluates the actual executor result and contributes reusable lesson drafts. "
            "Alpha can never declare its own lesson VERIFIED."
        ),
        permitted_action_ids=list(_ALL_ACTIONS),
        provider_profile="shared_default",
        prompt_version="alpha-v1.0.0",
        profile_version=1,
        enabled=True,
        memory_policy=MemoryPolicy(
            use_starter_pack=True,
            retrieval_top_k=3,
            max_retrieved_lessons=3,
            include_conditional=False,
            require_scope_match=True,
            record_experience=True,
            record_outcome=True,
        ),
        maximum_tool_steps=3,
        timeout_seconds=120.0,
        created_at=PROFILE_CREATED_AT,
    )


def build_beta_profile() -> AgentProfile:
    """Agent Beta - Database Optimization Specialist (cold-start knowledge transfer)."""
    return AgentProfile(
        agent_id="agent_beta",
        name="Beta",
        role=AgentRole.DATABASE_OPTIMIZATION,
        description=(
            "Database optimization specialist. Starts cold with empty private memory, consumes only "
            "scope-compatible lessons from the StarterPack, applies a retrieved verified lesson when "
            "compatible and records measured outcome feedback."
        ),
        permitted_action_ids=[
            ActionName.ANALYZE_TABLE,
            ActionName.CREATE_INDEX,
            ActionName.CACHE_READ_QUERY,
            ActionName.RETRY_WITH_BACKOFF,
        ],
        provider_profile="shared_default",
        prompt_version="beta-v1.0.0",
        profile_version=1,
        enabled=True,
        memory_policy=MemoryPolicy(
            use_starter_pack=True,
            retrieval_top_k=3,
            max_retrieved_lessons=3,
            include_conditional=False,
            require_scope_match=True,
            record_experience=True,
            record_outcome=True,
        ),
        maximum_tool_steps=3,
        timeout_seconds=120.0,
        created_at=PROFILE_CREATED_AT,
    )


def build_gamma_profile() -> AgentProfile:
    """Agent Gamma - Runbook / Adversarial Review Specialist (no execution tools)."""
    return AgentProfile(
        agent_id="agent_gamma",
        name="Gamma",
        role=AgentRole.RUNBOOK_ADVERSARIAL_REVIEW,
        description=(
            "Runbook and adversarial review specialist. Challenges overgeneralised lessons, exposes "
            "unsafe assumptions and compares claims with curated runbook references. Gamma has no "
            "permitted actions and cannot determine final lesson status."
        ),
        permitted_action_ids=[],
        provider_profile="shared_default",
        prompt_version="gamma-v1.0.0",
        profile_version=1,
        enabled=True,
        memory_policy=MemoryPolicy(
            use_starter_pack=False,
            retrieval_top_k=1,
            max_retrieved_lessons=1,
            include_conditional=False,
            require_scope_match=True,
            record_experience=True,
            record_outcome=False,
        ),
        maximum_tool_steps=0,
        timeout_seconds=120.0,
        created_at=PROFILE_CREATED_AT,
    )


def builtin_profiles() -> list[AgentProfile]:
    """Return fresh copies of the three built-in specialist profiles."""
    return [build_alpha_profile(), build_beta_profile(), build_gamma_profile()]


__all__ = [
    "PROFILE_CREATED_AT",
    "build_alpha_profile",
    "build_beta_profile",
    "build_gamma_profile",
    "builtin_profiles",
]
