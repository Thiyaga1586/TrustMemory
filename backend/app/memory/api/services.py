"""Wiring of Member 2 services for the HTTP layer.

``MemoryServices`` bundles one ``MemoryDatabase`` with every repository/service the
routes use. The application stores it on ``app.state.memory_services``; when absent it
is built lazily (thread-safe) on the first memory request, so importing or starting the
app never touches the database.

Configuration sources
---------------------
* Verification policy: the ``Settings`` passed to ``create_app`` (``app.state.settings``,
  ``verification_policy_version``), the same value Member 1's ``/health`` and
  ``/diagnostics`` report. ``VERIFICATION_POLICY_VERSION`` from the environment is only
  a fallback for an app without ``Settings``. Requests always apply the app's policy,
  even when ``app.state.memory_services`` was injected with another one
  (``policy_version_for`` / ``lifecycle_for``).
* Database: ``MemoryDatabaseSettings.from_env()`` (``MEMORY_DB_*``).
* Conflict scan bounds: ``ConflictScanLimits.from_env()`` (``MEMORY_CONFLICT_*``).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from fastapi import Request

from backend.app.contracts.base import utc_now
from backend.app.core.config import Settings
from backend.app.memory.conflicts import ConflictDetectionService, ConflictRepository, ConflictScanLimits
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
from backend.app.memory.lifecycle import LifecycleService, OutcomeRepository, policy_version_from_env
from backend.app.memory.repositories import AuditRepository, EpisodeRepository, LessonRepository
from backend.app.memory.repositories._base import Clock
from backend.app.memory.retrieval import RetrievalService, SearchIndex
from backend.app.memory.retrieval.embeddings import configured_provider
from backend.app.memory.retrieval.explorer import LessonExplorer
from backend.app.memory.trust import TrustPolicy, TrustService


@dataclass(frozen=True)
class MemoryServices:
    db: MemoryDatabase
    episodes: EpisodeRepository
    lessons: LessonRepository
    audit: AuditRepository
    lifecycle: LifecycleService
    outcomes: OutcomeRepository
    retrieval: RetrievalService
    trust: TrustService
    conflicts: ConflictRepository
    detector: ConflictDetectionService
    search_index: SearchIndex
    explorer: LessonExplorer

    @classmethod
    def from_database(
        cls,
        db: MemoryDatabase,
        *,
        initialize: bool = True,
        clock: Clock = utc_now,
        policy_version: str | None = None,
        trust_policy: TrustPolicy | None = None,
        scan_limits: ConflictScanLimits | None = None,
        strict_eligibility: bool = False,
    ) -> MemoryServices:
        if initialize:
            db.initialize()
        lessons = LessonRepository(db, clock=clock)
        outcomes = OutcomeRepository(db, clock=clock, review_on_failure=strict_eligibility)
        trust = TrustService(db, policy=trust_policy, clock=clock, lessons=lessons, outcomes=outcomes)
        conflicts = ConflictRepository(db, clock=clock)
        return cls(
            db=db,
            episodes=EpisodeRepository(db, clock=clock),
            lessons=lessons,
            audit=AuditRepository(db),
            lifecycle=LifecycleService(
                db, policy_version=policy_version or policy_version_from_env(), clock=clock, lessons=lessons
            ),
            outcomes=outcomes,
            retrieval=RetrievalService(
                db,
                clock=clock,
                lessons=lessons,
                trust=trust,
                embedding_provider=configured_provider(),
                strict_eligibility=strict_eligibility,
                policy_version=policy_version or policy_version_from_env(),
            ),
            trust=trust,
            conflicts=conflicts,
            detector=ConflictDetectionService(
                db, clock=clock, lessons=lessons, conflicts=conflicts, limits=scan_limits
            ),
            search_index=SearchIndex(db),
            explorer=LessonExplorer(db, clock=clock, lessons=lessons),
        )

    @classmethod
    def from_env(cls, settings: Settings | None = None) -> MemoryServices:
        """Database and scan limits from the environment; verification policy from ``settings``."""
        return cls.from_database(
            MemoryDatabase(MemoryDatabaseSettings.from_env()),
            policy_version=settings.verification_policy_version if settings is not None else None,
            scan_limits=ConflictScanLimits.from_env(),
            strict_eligibility=settings is not None and settings.dependency_mode == "live",
        )

    def lifecycle_for(self, *, policy_version: str, accept_simulated_reports: bool) -> LifecycleService:
        """``self.lifecycle`` when it already applies these policies, else an equivalent service that does."""
        current = self.lifecycle
        if (
            current.policy_version == policy_version
            and current.accept_simulated_reports == accept_simulated_reports
        ):
            return current
        return LifecycleService(
            self.db,
            policy_version=policy_version,
            accept_simulated_reports=accept_simulated_reports,
            clock=current._clock,
            lessons=self.lessons,
        )


_LOCK = threading.Lock()


def get_memory_services(request: Request) -> MemoryServices:
    """FastAPI dependency: the app's MemoryServices, created on first use."""
    services = getattr(request.app.state, "memory_services", None)
    if isinstance(services, MemoryServices):
        return services
    with _LOCK:
        services = getattr(request.app.state, "memory_services", None)
        if not isinstance(services, MemoryServices):
            services = MemoryServices.from_env(app_settings(request))
            request.app.state.memory_services = services
    return services


def app_settings(request: Request) -> Settings | None:
    """The ``Settings`` given to ``create_app`` (None for an app built without them)."""
    settings = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, Settings) else None


def policy_version_for(request: Request, services: MemoryServices) -> str:
    """The verification policy every memory request applies: the app's ``Settings`` first."""
    settings = app_settings(request)
    return settings.verification_policy_version if settings is not None else services.lifecycle.policy_version


def correlation_id_of(request: Request) -> str | None:
    value = getattr(request.state, "correlation_id", None)
    return value if isinstance(value, str) and value else None


__all__ = ["MemoryServices", "app_settings", "correlation_id_of", "get_memory_services", "policy_version_for"]
