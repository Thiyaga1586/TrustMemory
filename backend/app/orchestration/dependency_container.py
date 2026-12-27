"""Composition root for the Member 1 orchestration subsystem.

The container wires ports to adapters based on explicit configuration. There is no
silent fallback: production refuses the fake provider and refuses simulated
verification (see ``Settings`` / ``policies.enforce_report_mode``). Live Member 2
and Member 3 adapters do not exist in this branch; callers running with
``DEPENDENCY_MODE=live`` must inject port implementations explicitly, otherwise
startup fails with a clear configuration error.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.adapters.memory.fake_memory_client import FakeMemoryAdapter
from backend.app.adapters.verification.fake_verifier_client import FakeVerifierClient
from backend.app.agents.extractor import ExperienceExtractor
from backend.app.agents.registry import AgentRegistry
from backend.app.agents.runtime import AgentRuntime
from backend.app.core.config import Settings
from backend.app.core.errors import ConfigError
from backend.app.ports.action_executor_port import ActionExecutorPort
from backend.app.ports.memory_port import MemoryPort
from backend.app.ports.provider_port import ProviderPort
from backend.app.ports.verifier_port import VerifierPort
from backend.app.providers.factory import build_provider
from backend.app.transfer.lineage import LineageStore

from .agent_handoff import AgentHandoffService
from .modes import ModeService
from .pipeline import SharedVerificationPipeline
from .run_manager import RunManager


@dataclass
class DependencyContainer:
    """Fully wired application services for one Settings instance."""

    settings: Settings
    registry: AgentRegistry
    provider: ProviderPort
    memory: MemoryPort
    verifier: VerifierPort
    runtime: AgentRuntime
    extractor: ExperienceExtractor
    pipeline: SharedVerificationPipeline
    mode_service: ModeService
    run_manager: RunManager
    handoff: AgentHandoffService
    lineage_store: LineageStore | None = None

    def dependencies(self) -> list:
        """Descriptors for every dependency actually wired into the container."""
        verifier = self.verifier
        descriptors = [
            self.provider.describe(),
            self.memory.describe(),
            verifier.describe(),
        ]
        executor = getattr(verifier, "action_executor", None)
        if isinstance(executor, ActionExecutorPort):
            descriptors.append(executor.describe())
        return descriptors


def build_container(
    settings: Settings,
    *,
    provider: ProviderPort | None = None,
    memory: MemoryPort | None = None,
    verifier: VerifierPort | None = None,
    registry: AgentRegistry | None = None,
    lineage_store: LineageStore | None = None,
) -> DependencyContainer:
    """Build the dependency graph. Never falls back from live to fake."""
    registry = registry or AgentRegistry.with_builtin_agents()
    provider = provider or build_provider(settings)

    if settings.dependency_mode == "fake":
        if not settings.fake_dependencies_allowed:
            raise ConfigError(
                "DEPENDENCY_MODE=fake is not permitted in this environment "
                f"(APP_ENV={settings.app_env}); set DEPENDENCY_MODE=live with Member 2/3 adapters."
            )
        if memory is None:
            memory = FakeMemoryAdapter(policy_version=settings.verification_policy_version)
        if verifier is None:
            verifier = FakeVerifierClient(policy_version=settings.verification_policy_version)
    else:
        if memory is None or verifier is None:
            raise ConfigError(
                "DEPENDENCY_MODE=live requires Member 2 (memory) and Member 3 (verifier) "
                "adapters implementing MemoryPort and VerifierPort. They are not part of "
                "the Member 1 branch; inject them explicitly or use DEPENDENCY_MODE=fake "
                "outside production."
            )

    if lineage_store is None and isinstance(memory, LiveMemoryAdapter):
        db_path = str(memory.services.db.path)
        lineage_store = LineageStore(f"{db_path}.transfer.sqlite3")

    runtime = AgentRuntime(
        provider=provider,
        registry=registry,
        action_executor=verifier,
        settings=settings,
    )
    extractor = ExperienceExtractor()
    pipeline = SharedVerificationPipeline(memory=memory, verifier=verifier, settings=settings)
    mode_service = ModeService(
        settings=settings,
        registry=registry,
        provider=provider,
        memory=memory,
        verifier=verifier,
        runtime=runtime,
        extractor=extractor,
        pipeline=pipeline,
        lineage_store=lineage_store,
    )
    run_manager = RunManager(max_entries=settings.run_store_max_entries)
    handoff = AgentHandoffService(registry=registry, mode_service=mode_service)
    return DependencyContainer(
        settings=settings,
        registry=registry,
        provider=provider,
        memory=memory,
        verifier=verifier,
        runtime=runtime,
        extractor=extractor,
        pipeline=pipeline,
        mode_service=mode_service,
        run_manager=run_manager,
        handoff=handoff,
        lineage_store=lineage_store,
    )


__all__ = ["DependencyContainer", "build_container"]
