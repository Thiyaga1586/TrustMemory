"""Live OpenAI-compatible chat-completions provider adapter.

Configuration is read from the environment by ``Settings``; no model IDs or keys are
hardcoded here. Transport failures are normalised into ``ProviderCallError`` subclasses
with bounded retries for transient failures (timeouts, HTTP 429, HTTP 5xx).
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

import httpx

from backend.app.contracts.base import utc_now
from backend.app.contracts.enums import ProviderMode, StructuredOutputSchema
from backend.app.contracts.providers import ProviderRequest, ProviderResponse, ProviderUsage
from backend.app.ports.base import DependencyDescriptor
from .base import parse_json_object, redact_diagnostic
from .exceptions import (
    ProviderAuthCallError,
    ProviderBadResponseCallError,
    ProviderCallError,
    ProviderNotConfiguredError,
    ProviderRateLimitedCallError,
    ProviderTimeoutCallError,
    ProviderUnavailableCallError,
    ProviderGenerationCallError,
)
from .prompts import JSON_OUTPUT_CONTRACT
from .response_models import RESPONSE_MODEL_BY_SCHEMA

PROVIDER_NAME = "openai_compatible"
ADAPTER_NAME = "OpenAICompatibleProvider"
_MAX_RETRY_AFTER_SECONDS = 5.0


class OpenAICompatibleProvider:
    """ProviderPort implementation for any OpenAI-compatible /chat/completions endpoint."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model_id: str,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        max_output_tokens: int = 1200,
        retry_backoff_seconds: float = 0.5,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        local_ollama: bool = False,
    ) -> None:
        if not api_key or not base_url or not model_id:
            raise ProviderNotConfiguredError(
                "OpenAI-compatible provider requires LLM_API_KEY, LLM_BASE_URL and LLM_MODEL.",
                request_id="config",
                provider=PROVIDER_NAME,
                model_id=model_id or "unconfigured",
            )
        if not (base_url.startswith("http://") or base_url.startswith("https://")):
            raise ProviderNotConfiguredError(
                "LLM_BASE_URL must be an http(s) URL.",
                request_id="config",
                provider=PROVIDER_NAME,
                model_id=model_id,
            )
        self._local_ollama = local_ollama
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model_id = model_id
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._max_output_tokens = max_output_tokens
        self._retry_backoff_seconds = max(0.0, retry_backoff_seconds)
        self._retry_delay_cap_seconds = _MAX_RETRY_AFTER_SECONDS
        self._minimum_retry_delay_seconds = 0.0
        self._transport = transport
        self._sleep = sleep_fn

    def with_retry_limit(self, max_retries: int):
        """Copy configuration for a direct route without changing shared fallback policy."""
        from copy import copy
        if not 0 <= max_retries <= 4:
            raise ValueError("max_retries must be between zero and four")
        provider = copy(self)
        provider._max_retries = max_retries
        provider._retry_delay_cap_seconds = 60.0
        provider._retry_backoff_seconds = 15.0
        provider._minimum_retry_delay_seconds = 15.0
        return provider

    def describe(self) -> DependencyDescriptor:
        return DependencyDescriptor(
            dependency="provider",
            implementation="OllamaProvider" if self._local_ollama else ADAPTER_NAME,
            mode=ProviderMode.LIVE,
            is_simulated=False,
            notes="Local Ollama inference." if self._local_ollama else "Live OpenAI-compatible chat completions provider. Credentials and base URL are not shown.",
        )

    # ------------------------------------------------------------------ helpers
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _retry_delay(self, response: httpx.Response | None, attempt: int) -> float:
        if response is not None:
            retry_after = response.headers.get("retry-after")
            if retry_after is not None:
                try:
                    parsed = float(retry_after)
                    if parsed >= 0:
                        return max(self._minimum_retry_delay_seconds, min(parsed, self._retry_delay_cap_seconds))
                except ValueError:
                    pass
        return min(self._retry_backoff_seconds * (2 ** (attempt - 1)), self._retry_delay_cap_seconds)

    def _response(
        self,
        request: ProviderRequest,
        *,
        output: dict[str, Any] | None,
        attempts: int,
        model_id: str | None = None,
        parse_error: str | None = None,
        diagnostic_reference: str | None = None,
        usage: ProviderUsage | None = None,
        latency_ms: float = 0.0,
    ) -> ProviderResponse:
        return ProviderResponse(
            request_id=request.request_id,
            provider_mode=ProviderMode.LIVE,
            provider="ollama" if self._local_ollama else PROVIDER_NAME,
            model_id=(model_id or self._model_id)[:128],
            adapter="OllamaProvider" if self._local_ollama else ADAPTER_NAME,
            expected_schema=request.expected_schema,
            output=output,
            parse_error=parse_error,
            diagnostic_reference=redact_diagnostic(diagnostic_reference),
            latency_ms=latency_ms,
            attempts=attempts,
            usage=usage,
            created_at=utc_now(),
        )

    # ------------------------------------------------------------------- public
    def generate_structured(self, request: ProviderRequest) -> ProviderResponse:
        if request.expected_schema not in JSON_OUTPUT_CONTRACT:
            raise ProviderBadResponseCallError(
                "Unsupported structured output schema for this provider.",
                request_id=request.request_id,
                provider=PROVIDER_NAME,
                model_id=self._model_id,
            )

        url = f"{self._base_url}/chat/completions"
        body = {
            "model": self._model_id,
            "messages": [
                {
                    "role": "system",
                    "content": request.system_prompt + "\n\n" + JSON_OUTPUT_CONTRACT[request.expected_schema]
                    + ("" if self._local_ollama or self._model_id in {"openai/gpt-oss-120b", "openai/gpt-oss-20b"} else
                       "\nThe complete response JSON Schema follows. All nested fields must conform.\n"
                       + json.dumps(RESPONSE_MODEL_BY_SCHEMA[request.expected_schema].model_json_schema())),
                },
                {"role": "user", "content": json.dumps(request.user_payload, ensure_ascii=True)},
            ],
            "temperature": request.temperature,
            "max_tokens": self._max_output_tokens,
            "response_format": {"type": "json_object"},
            "stream": False,
        }
        if self._model_id in {"openai/gpt-oss-120b", "openai/gpt-oss-20b"}:
            body["reasoning_effort"] = "low"
            body["include_reasoning"] = False
            if request.expected_schema is StructuredOutputSchema.EXTRACTION_RESPONSE:
                body["max_tokens"] = max(self._max_output_tokens, 2400)
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.expected_schema.value,
                    "strict": False,
                    "schema": RESPONSE_MODEL_BY_SCHEMA[request.expected_schema].model_json_schema(),
                },
            }
        if self._local_ollama:
            body["reasoning_effort"] = "none"
            body["max_tokens"] = max(self._max_output_tokens, 2400)
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": request.expected_schema.value,
                "schema": RESPONSE_MODEL_BY_SCHEMA[request.expected_schema].model_json_schema(),
            }}
        if self._local_ollama:
            body["messages"][0]["content"] += " Keep explanations brief. Do not invent preconditions. If a material condition is unsupported, abstain."
            if request.expected_schema is StructuredOutputSchema.EXTRACTION_RESPONSE:
                task = request.user_payload.get("task_context", {})
                positive = [f"fixture {task.get('fixture_id')} is available",
                            f"query template is {task.get('query_template_id')}",
                            f"database version is {task.get('database_version')}",
                            f"workload profile is {task.get('workload_profile')}"]
                avoid = [f"workload is not {task.get('workload_profile')}",
                         f"database engine is not {task.get('database_engine')}",
                         f"fixture is not {task.get('fixture_id')}"]
                schema = body["response_format"]["json_schema"]["schema"]
                for key, allowed in (("preconditions", positive), ("avoid_when", avoid)):
                    schema["properties"][key]["items"] = {"type": "string", "enum": allowed}
                scope = schema.get("$defs", {}).get("LessonScope", {}).get("properties", {})
                for key, allowed in (("required_conditions", positive), ("avoid_conditions", avoid)):
                    if key in scope:
                        scope[key]["items"] = {"type": "string", "enum": allowed}
        if self._local_ollama:
            url = self._base_url.removesuffix("/v1") + "/api/chat"
            body = {"model": self._model_id, "messages": body["messages"],
                    "format": body["response_format"]["json_schema"]["schema"],
                    "think": False, "stream": False, "keep_alive": "10m",
                    "options": {"temperature": 0, "num_predict": 1600, "num_ctx": 8192}}
        max_attempts = max(0, min(request.max_retries, self._max_retries)) + 1
        timeout = min(request.timeout_seconds, self._timeout_seconds)
        last_error: ProviderCallError | None = None

        started = time.monotonic()
        with httpx.Client(timeout=timeout, transport=self._transport) as client:
            for attempt in range(1, max_attempts + 1):
                response: httpx.Response | None = None
                try:
                    response = client.post(url, headers=self._headers(), json=body)
                except httpx.TimeoutException:
                    last_error = ProviderTimeoutCallError(
                        "Provider request timed out.",
                        request_id=request.request_id,
                        provider=PROVIDER_NAME,
                        model_id=self._model_id,
                        attempts=attempt,
                    )
                except httpx.TransportError:
                    last_error = ProviderUnavailableCallError(
                        "Provider endpoint could not be reached.",
                        request_id=request.request_id,
                        provider=PROVIDER_NAME,
                        model_id=self._model_id,
                        attempts=attempt,
                    )
                else:
                    status = response.status_code
                    if status == 400:
                        try:
                            error = response.json().get("error", {})
                        except (ValueError, AttributeError):
                            error = {}
                        if isinstance(error, dict) and error.get("code") == "json_validate_failed":
                            raise ProviderGenerationCallError(
                                "Provider could not generate schema-valid JSON.",
                                request_id=request.request_id, provider=PROVIDER_NAME,
                                model_id=self._model_id, attempts=attempt, http_status=400,
                            )
                    if status == 200:
                        return self._parse_success(request, response, attempt, started)
                    if status in (401, 403):
                        raise ProviderAuthCallError(
                            "Provider rejected the configured credentials.",
                            request_id=request.request_id,
                            provider=PROVIDER_NAME,
                            model_id=self._model_id,
                            attempts=attempt,
                            http_status=status,
                        )
                    if status == 429:
                        last_error = ProviderRateLimitedCallError(
                            "Provider rate limit reached (HTTP 429).",
                            request_id=request.request_id,
                            provider=PROVIDER_NAME,
                            model_id=self._model_id,
                            attempts=attempt,
                            http_status=status,
                        )
                    elif 500 <= status <= 599:
                        last_error = ProviderUnavailableCallError(
                            f"Provider returned a server error (HTTP {status}).",
                            request_id=request.request_id,
                            provider=PROVIDER_NAME,
                            model_id=self._model_id,
                            attempts=attempt,
                            http_status=status,
                        )
                    else:
                        raise ProviderBadResponseCallError(
                            f"Provider rejected the request (HTTP {status}).",
                            request_id=request.request_id,
                            provider=PROVIDER_NAME,
                            model_id=self._model_id,
                            attempts=attempt,
                            http_status=status,
                            diagnostic_reference=redact_diagnostic(response.text, limit=300),
                        )

                if attempt < max_attempts:
                    self._sleep(self._retry_delay(response, attempt))

        assert last_error is not None  # for type checkers; loop always sets it on failure
        raise last_error

    def _parse_success(
        self,
        request: ProviderRequest,
        response: httpx.Response,
        attempt: int,
        started: float,
    ) -> ProviderResponse:
        try:
            envelope = response.json()
            if self._local_ollama and isinstance(envelope, dict) and isinstance(envelope.get("message"), dict):
                def count(key):
                    value = envelope.get(key)
                    return value if type(value) is int and value >= 0 else 0
                prompt_count, output_count = count("prompt_eval_count"), count("eval_count")
                envelope = {"model": envelope.get("model", self._model_id),
                            "choices": [{"message": {"content": envelope["message"].get("content", "")}}],
                            "usage": {"prompt_tokens": prompt_count,
                                      "completion_tokens": output_count,
                                      "total_tokens": prompt_count + output_count}}
        except ValueError:
            raise ProviderBadResponseCallError(
                "Provider returned a non-JSON response envelope.",
                request_id=request.request_id,
                provider=PROVIDER_NAME,
                model_id=self._model_id,
                attempts=attempt,
                http_status=response.status_code,
            ) from None
        if not isinstance(envelope, dict):
            raise ProviderBadResponseCallError(
                "Provider response envelope was not a JSON object.",
                request_id=request.request_id,
                provider=PROVIDER_NAME,
                model_id=self._model_id,
                attempts=attempt,
                http_status=response.status_code,
            )
        choices = envelope.get("choices")
        content: Any = None
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            message = choices[0].get("message")
            if isinstance(message, dict):
                content = message.get("content")
        if not isinstance(content, str):
            return self._response(
                request,
                output=None,
                attempts=attempt,
                parse_error="Provider response did not contain a message content string.",
                diagnostic_reference=redact_diagnostic(json.dumps(envelope), limit=300),
            )

        model_id = envelope.get("model") if isinstance(envelope.get("model"), str) else self._model_id
        usage = _parse_usage(envelope.get("usage"))
        latency_ms = round((time.monotonic() - started) * 1000.0, 3)
        try:
            parsed = parse_json_object(content)
        except ValueError as exc:
            return self._response(
                request,
                output=None,
                attempts=attempt,
                model_id=model_id,
                parse_error=str(exc),
                diagnostic_reference=content,
                usage=usage,
                latency_ms=latency_ms,
            )
        return self._response(
            request,
            output=parsed,
            attempts=attempt,
            model_id=model_id,
            usage=usage,
            latency_ms=latency_ms,
        )


def _parse_usage(raw: Any) -> ProviderUsage | None:
    if not isinstance(raw, dict):
        return None
    fields: dict[str, int | None] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = raw.get(key)
        fields[key] = value if isinstance(value, int) and value >= 0 else None
    if all(value is None for value in fields.values()):
        return None
    return ProviderUsage(**fields)


__all__ = ["ADAPTER_NAME", "OpenAICompatibleProvider", "PROVIDER_NAME"]
