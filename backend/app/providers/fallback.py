"""Explicit live-only failover for Groq models and a local Ollama instance."""

import logging
import time

import httpx

from backend.app.contracts.enums import ProviderMode
from backend.app.ports.base import DependencyDescriptor
from .exceptions import ProviderCallError, ProviderRateLimitedCallError, ProviderTimeoutCallError, ProviderUnavailableCallError, ProviderGenerationCallError
from .llm_provider import OpenAICompatibleProvider

logger = logging.getLogger(__name__)
TRANSIENT = (ProviderRateLimitedCallError, ProviderTimeoutCallError, ProviderUnavailableCallError, ProviderGenerationCallError)


class LiveFallbackProvider:
    def __init__(self, api_key, *, timeout_seconds=30, max_output_tokens=1200,
                 ollama_url="http://127.0.0.1:11434", ollama_model="qwen3.5:9b",
                 transport=None, health_check=None):
        self.ollama_url = ollama_url.rstrip("/")
        self.ollama_model = ollama_model
        self.transport = transport
        self.health_check = health_check or self._ollama_ready
        common = dict(max_retries=0, max_output_tokens=max_output_tokens, transport=transport)
        self.routes = [
            ("groq", model, OpenAICompatibleProvider(api_key=api_key,
                base_url="https://api.groq.com/openai/v1", model_id=model,
                timeout_seconds=timeout_seconds, **common))
            for model in ("openai/gpt-oss-120b", "openai/gpt-oss-20b")
        ]
        self.routes.append(("ollama", ollama_model, OpenAICompatibleProvider(
            api_key="ollama", base_url=self.ollama_url + "/v1", model_id=ollama_model,
            timeout_seconds=120, local_ollama=True, **common)))

    def _ollama_ready(self):
        try:
            with httpx.Client(timeout=2, transport=self.transport) as client:
                response = client.get(self.ollama_url + "/api/tags")
                response.raise_for_status()
                return any(m.get("name") == self.ollama_model or m.get("model") == self.ollama_model
                           for m in response.json().get("models", []))
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            return False

    def describe(self):
        return DependencyDescriptor(dependency="provider", implementation="LiveFallbackProvider",
            mode=ProviderMode.LIVE, is_simulated=False,
            notes="Groq 120B, Groq 20B, then local Ollama on transient failures.")

    def generate_structured(self, request):
        last_error = None
        deadline = time.monotonic() + request.timeout_seconds
        for provider, model, adapter in self.routes:
            remaining = deadline - time.monotonic()
            if remaining < 1:
                break
            if provider == "ollama" and not self.health_check():
                logger.warning("Local Ollama model is unavailable")
                break
            try:
                remaining = deadline - time.monotonic()
                if remaining < 1:
                    break
                budget = remaining if provider == "ollama" else min(15.0, max(1.0, remaining / 3))
                local_request = request.model_copy(update={"timeout_seconds": budget})
                response = adapter.generate_structured(local_request)
                logger.info("Selected live provider %s model %s", provider, model)
                return response.model_copy(update={"provider": provider, "model_id": model})
            except TRANSIENT as exc:
                last_error = exc
                logger.warning("Transient provider failure for %s model %s", provider, model)
        if last_error is not None:
            raise last_error
        raise ProviderCallError("No live provider is available.", request_id=request.request_id,
                                provider="fallback", model_id="unavailable")
