"""Environment-based configuration for Member 1.

Secrets are read from the environment only and are never logged or returned by any
API. Configuration is validated at application startup.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Literal, Mapping

from .errors import ConfigError

_SECRET_ENV_KEYS = ("LLM_API_KEY",)


def _parse_bool(raw: str | None, *, default: bool, name: str) -> bool:
    if raw is None or raw.strip() == "":
        return default
    lowered = raw.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"Configuration value {name} must be a boolean (true/false).")


def _parse_int(raw: str | None, *, default: int, name: str, minimum: int, maximum: int) -> int:
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"Configuration value {name} must be an integer.") from exc
    if value < minimum or value > maximum:
        raise ConfigError(f"Configuration value {name} must be between {minimum} and {maximum}.")
    return value


def _parse_float(raw: str | None, *, default: float, name: str, minimum: float, maximum: float) -> float:
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"Configuration value {name} must be a number.") from exc
    if value < minimum or value > maximum:
        raise ConfigError(f"Configuration value {name} must be between {minimum} and {maximum}.")
    return value


@dataclass(frozen=True)
class Settings:
    """Validated runtime settings."""

    app_env: Literal["development", "test", "production"] = "development"
    debug: bool = False
    demo_mode: bool = True
    log_level: str = "INFO"

    # Provider configuration
    llm_provider: Literal["fake", "openai_compatible"] = "fake"
    llm_base_url: str = ""
    llm_api_key: str = field(default="", repr=False)
    llm_model: str = ""
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2
    llm_temperature: float = 0.0
    llm_max_output_tokens: int = 1200
    agent_fake_provider: bool = True

    # Agent limits
    agent_max_tool_steps: int = 3
    agent_timeout_seconds: float = 30.0
    agent_output_validation_repair_attempts: int = 1

    # Dependency mode: "fake" uses deterministic in-repo fakes; "live" uses the
    # unavailable/live adapters supplied by Members 2 and 3.
    dependency_mode: Literal["fake", "live"] = "fake"
    allow_simulated_dependencies: bool = True
    verification_policy_version: str = "verification-policy-2026.1"

    # Run store / HTTP
    run_store_max_entries: int = 500
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")
    provider_name: str = "fake"
    provider_adapter: str = "FakeProvider"

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def fake_dependencies_allowed(self) -> bool:
        """Fake M2/M3 adapters may only be used when explicitly permitted."""
        if self.dependency_mode != "fake":
            return False
        return not self.is_production or self.allow_simulated_dependencies

    @property
    def use_fake_provider(self) -> bool:
        return self.llm_provider == "fake"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        source = os.environ if env is None else env

        app_env_raw = (source.get("APP_ENV") or "development").strip().lower()
        if app_env_raw not in {"development", "test", "production"}:
            raise ConfigError("APP_ENV must be one of development, test, production.")
        app_env: Literal["development", "test", "production"] = app_env_raw  # type: ignore[assignment]

        debug = _parse_bool(source.get("DEBUG"), default=False, name="DEBUG")
        demo_mode = _parse_bool(source.get("DEMO_MODE"), default=True, name="DEMO_MODE")
        log_level = (source.get("LOG_LEVEL") or "INFO").strip().upper()
        if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ConfigError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR or CRITICAL.")

        # Provider selection: LLM_PROVIDER takes precedence; AGENT_FAKE_PROVIDER is
        # only consulted when LLM_PROVIDER is not set. There is no silent fallback
        # from openai_compatible to fake.
        llm_provider_raw = source.get("LLM_PROVIDER")
        if llm_provider_raw is not None and llm_provider_raw.strip() != "":
            provider = llm_provider_raw.strip().lower()
            if provider not in {"fake", "openai_compatible"}:
                raise ConfigError("LLM_PROVIDER must be 'fake' or 'openai_compatible'.")
            agent_fake_provider = provider == "fake"
        else:
            agent_fake_flag = _parse_bool(source.get("AGENT_FAKE_PROVIDER"), default=True, name="AGENT_FAKE_PROVIDER")
            provider = "fake" if agent_fake_flag else "openai_compatible"
            agent_fake_provider = agent_fake_flag
        llm_provider: Literal["fake", "openai_compatible"] = provider  # type: ignore[assignment]

        llm_base_url = (source.get("LLM_BASE_URL") or "").strip().rstrip("/")
        llm_api_key = (source.get("LLM_API_KEY") or "").strip()
        llm_model = (source.get("LLM_MODEL") or "").strip()
        llm_timeout = _parse_float(source.get("LLM_TIMEOUT_SECONDS"), default=30.0, name="LLM_TIMEOUT_SECONDS", minimum=1.0, maximum=120.0)
        llm_retries = _parse_int(source.get("LLM_MAX_RETRIES"), default=2, name="LLM_MAX_RETRIES", minimum=0, maximum=4)
        llm_temperature = _parse_float(source.get("LLM_TEMPERATURE"), default=0.0, name="LLM_TEMPERATURE", minimum=0.0, maximum=1.0)
        llm_max_tokens = _parse_int(source.get("LLM_MAX_OUTPUT_TOKENS"), default=1200, name="LLM_MAX_OUTPUT_TOKENS", minimum=64, maximum=16000)

        agent_steps = _parse_int(source.get("AGENT_MAX_TOOL_STEPS"), default=3, name="AGENT_MAX_TOOL_STEPS", minimum=0, maximum=3)
        agent_timeout = _parse_float(source.get("AGENT_TIMEOUT_SECONDS"), default=30.0, name="AGENT_TIMEOUT_SECONDS", minimum=1.0, maximum=300.0)

        dependency_mode_raw = (source.get("DEPENDENCY_MODE") or "fake").strip().lower()
        if dependency_mode_raw not in {"fake", "live"}:
            raise ConfigError("DEPENDENCY_MODE must be 'fake' or 'live'.")
        dependency_mode: Literal["fake", "live"] = dependency_mode_raw  # type: ignore[assignment]
        allow_simulated = _parse_bool(
            source.get("ALLOW_SIMULATED_DEPENDENCIES"),
            default=app_env != "production",
            name="ALLOW_SIMULATED_DEPENDENCIES",
        )

        run_store_max = _parse_int(source.get("RUN_STORE_MAX_ENTRIES"), default=500, name="RUN_STORE_MAX_ENTRIES", minimum=10, maximum=10000)
        policy_version = (source.get("VERIFICATION_POLICY_VERSION") or "verification-policy-2026.1").strip()
        if not policy_version or len(policy_version) > 64:
            raise ConfigError("VERIFICATION_POLICY_VERSION must be 1-64 characters.")

        cors_raw = source.get("CORS_ORIGINS") or "http://localhost:5173,http://127.0.0.1:5173"
        cors_origins = tuple(origin.strip() for origin in cors_raw.split(",") if origin.strip())
        for origin in cors_origins:
            if not (origin.startswith("http://") or origin.startswith("https://")):
                raise ConfigError("CORS_ORIGINS entries must start with http:// or https://.")

        if llm_provider == "openai_compatible":
            if not llm_base_url or not (llm_base_url.startswith("http://") or llm_base_url.startswith("https://")):
                raise ConfigError("LLM_BASE_URL must be an http(s) URL when LLM_PROVIDER=openai_compatible.")
            if not llm_api_key:
                raise ConfigError("LLM_API_KEY must be set when LLM_PROVIDER=openai_compatible.")
            if not llm_model:
                raise ConfigError("LLM_MODEL must be set when LLM_PROVIDER=openai_compatible.")

        if app_env == "production" and dependency_mode == "fake" and not allow_simulated:
            raise ConfigError(
                "Production mode refuses fake dependencies. Set DEPENDENCY_MODE=live or explicitly "
                "set ALLOW_SIMULATED_DEPENDENCIES=true for a demo deployment."
            )

        if llm_provider == "fake":
            provider_name = "fake"
            provider_adapter = "FakeProvider"
        else:
            provider_name = "openai_compatible"
            provider_adapter = "OpenAICompatibleProvider"

        return cls(
            app_env=app_env,
            debug=debug,
            demo_mode=demo_mode,
            log_level=log_level,
            llm_provider=llm_provider,
            llm_base_url=llm_base_url,
            llm_api_key=llm_api_key,
            llm_model=llm_model,
            llm_timeout_seconds=llm_timeout,
            llm_max_retries=llm_retries,
            llm_temperature=llm_temperature,
            llm_max_output_tokens=llm_max_tokens,
            agent_fake_provider=agent_fake_provider,
            agent_max_tool_steps=agent_steps,
            agent_timeout_seconds=agent_timeout,
            agent_output_validation_repair_attempts=1,
            dependency_mode=dependency_mode,
            allow_simulated_dependencies=allow_simulated,
            verification_policy_version=policy_version,
            run_store_max_entries=run_store_max,
            cors_origins=cors_origins,
            provider_name=provider_name,
            provider_adapter=provider_adapter,
        )

    def public_diagnostics(self) -> dict[str, object]:
        """Non-secret configuration summary suitable for health/diagnostics endpoints."""
        return {
            "app_env": self.app_env,
            "debug": self.debug,
            "demo_mode": self.demo_mode,
            "llm_provider": self.llm_provider,
            "llm_model": self.llm_model if self.llm_provider != "fake" else "fake-deterministic-v1",
            "llm_base_url_configured": bool(self.llm_base_url),
            "llm_api_key_configured": bool(self.llm_api_key),
            "llm_timeout_seconds": self.llm_timeout_seconds,
            "llm_max_retries": self.llm_max_retries,
            "agent_max_tool_steps": self.agent_max_tool_steps,
            "agent_timeout_seconds": self.agent_timeout_seconds,
            "dependency_mode": self.dependency_mode,
            "allow_simulated_dependencies": self.allow_simulated_dependencies,
            "verification_policy_version": self.verification_policy_version,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()


def reset_settings_cache() -> None:
    get_settings.cache_clear()


__all__ = ["Settings", "get_settings", "reset_settings_cache", "_SECRET_ENV_KEYS"]
