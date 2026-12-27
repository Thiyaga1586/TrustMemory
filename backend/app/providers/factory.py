"""Provider factory. There is deliberately NO silent fallback to the fake provider."""

from __future__ import annotations

import httpx
import os

from backend.app.core.config import Settings
from backend.app.ports.provider_port import ProviderPort
from .exceptions import ProviderNotConfiguredError
from .fake_provider import FakeProvider
from .llm_provider import OpenAICompatibleProvider


def build_provider(
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
    sleep_fn=None,
) -> ProviderPort:
    """Build exactly the provider selected by validated settings."""
    if settings.llm_provider == "fake":
        if settings.app_env == "production" and not settings.allow_simulated_dependencies:
            raise ProviderNotConfiguredError(
                "Production mode refuses the fake provider. Configure LLM_PROVIDER=openai_compatible.",
                request_id="config",
                provider="fake",
                model_id="fake-deterministic-v1",
            )
        return FakeProvider()
    if settings.llm_provider == "openai_compatible":
        if os.environ.get("LLM_FALLBACK_ENABLED", "").lower() in ("1", "true", "yes"):
            from .fallback import LiveFallbackProvider
            return LiveFallbackProvider(settings.llm_api_key,
                timeout_seconds=settings.llm_timeout_seconds,
                max_output_tokens=settings.llm_max_output_tokens, transport=transport,
                ollama_url=os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
                ollama_model=os.environ.get("OLLAMA_MODEL", "qwen3.5:9b"))
        kwargs = {}
        if sleep_fn is not None:
            kwargs["sleep_fn"] = sleep_fn
        return OpenAICompatibleProvider(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            model_id=settings.llm_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            max_output_tokens=settings.llm_max_output_tokens,
            transport=transport,
            local_ollama=os.environ.get("LLM_LOCAL_OLLAMA", "").lower() in ("1", "true", "yes"),
            **kwargs,
        )
    raise ProviderNotConfiguredError(
        "Unsupported LLM_PROVIDER value.",
        request_id="config",
        provider=str(settings.llm_provider),
        model_id="unconfigured",
    )


__all__ = ["build_provider"]
