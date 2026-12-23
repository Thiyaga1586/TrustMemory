"""Shared three-mode orchestration bounded context."""

from .agent_handoff import AgentHandoffService, HandoffRecord
from .dependency_container import DependencyContainer, build_container
from .modes import ModeService
from .pipeline import PipelineAbort, SharedVerificationPipeline, VerificationOutcome
from .policies import (
    enforce_report_mode,
    lesson_scope_compatible,
    runbook_is_trusted_reference,
    validate_verification_report,
)
from .result_builder import build_claim_views, build_mode_result, dependency_simulation_summary
from .run_manager import RunManager
from .state_machine import (
    ALLOWED_TRANSITIONS,
    TERMINAL_STATES,
    OrchestrationState,
    OrchestrationStateMachine,
)

__all__ = [
    "ALLOWED_TRANSITIONS",
    "AgentHandoffService",
    "DependencyContainer",
    "HandoffRecord",
    "ModeService",
    "OrchestrationState",
    "OrchestrationStateMachine",
    "PipelineAbort",
    "RunManager",
    "SharedVerificationPipeline",
    "TERMINAL_STATES",
    "VerificationOutcome",
    "build_claim_views",
    "build_container",
    "build_mode_result",
    "dependency_simulation_summary",
    "enforce_report_mode",
    "lesson_scope_compatible",
    "runbook_is_trusted_reference",
    "validate_verification_report",
]
