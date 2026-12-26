"""Provider abstraction tests: fake determinism, live adapter via MockTransport, factory/config."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from backend.app.contracts.enums import ProviderMode, ProviderPurpose, StructuredOutputSchema
from backend.app.contracts.providers import ProviderRequest
from backend.app.core.config import Settings
from backend.app.core.errors import ConfigError
from backend.app.providers import (
    FakeProvider,
    OpenAICompatibleProvider,
    ProviderAuthCallError,
    ProviderBadResponseCallError,
    ProviderNotConfiguredError,
    ProviderRateLimitedCallError,
    ProviderTimeoutCallError,
    ProviderUnavailableCallError,
    build_provider,
)
from backend.app.providers.fake_provider import FAKE_ADAPTER, FAKE_MODEL_ID, FAKE_PROVIDER_NAME, SCENARIOS

FIXTURES = Path(__file__).resolve().parents[2] / "app" / "contracts" / "fixtures" / "valid"


def fixture_request(**overrides: Any) -> ProviderRequest:
    payload = json.loads((FIXTURES / "provider_request.json").read_text(encoding="utf-8"))
    payload.update(overrides)
    return ProviderRequest.model_validate(payload)


def scenario_request(scenario: str) -> ProviderRequest:
    payload = json.loads((FIXTURES / "provider_request.json").read_text(encoding="utf-8"))
    payload["user_payload"]["task_context"]["task_metadata"]["fake_scenario"] = scenario
    return ProviderRequest.model_validate(payload)


def chat_completion(content: str, *, model: str = "demo-model", usage: dict[str, int] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "chatcmpl-test",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
    }
    if usage is not None:
        body["usage"] = usage
    return body


# ------------------------------------------------------------------ fake provider
def test_fake_provider_describes_itself_as_fake() -> None:
    desc = FakeProvider().describe()
    assert desc.dependency == "provider"
    assert desc.mode is ProviderMode.FAKE
    assert desc.is_simulated is True
    assert desc.implementation == "FakeProvider"


def test_fake_provider_is_deterministic_and_labelled() -> None:
    provider = FakeProvider()
    request = fixture_request()
    first = provider.generate_structured(request)
    second = provider.generate_structured(request)
    assert first.provider_mode is ProviderMode.FAKE
    assert first.provider == FAKE_PROVIDER_NAME
    assert first.model_id == FAKE_MODEL_ID
    assert first.adapter == FAKE_ADAPTER
    assert first.output == second.output
    assert first.request_id == request.request_id
    assert first.output is not None and first.output["proposed_action"]["action_id"] == "create_index"


def test_fake_provider_covers_all_documented_scenarios() -> None:
    provider = FakeProvider()
    for scenario in sorted(SCENARIOS):
        if scenario in {"runbook_contradiction", "runbook_prompt_injection"}:
            continue
        request = scenario_request(scenario)
        if scenario == "provider_timeout":
            with pytest.raises(ProviderTimeoutCallError):
                provider.generate_structured(request)
            continue
        if scenario == "rate_limited":
            with pytest.raises(ProviderRateLimitedCallError):
                provider.generate_structured(request)
            continue
        response = provider.generate_structured(request)
        assert response.provider_mode is ProviderMode.FAKE
        if scenario == "invalid_json":
            assert response.output is None and response.parse_error
        elif scenario == "abstain":
            assert response.output is not None and response.output.get("abstain") is True
        elif scenario == "invalid_action_spec":
            assert response.output is not None
        else:
            assert response.output is not None or response.parse_error is not None


def test_fake_provider_raises_timeout_rate_limit_and_bad_json() -> None:
    provider = FakeProvider()
    # The fake must never make network calls or return live labels.
    with pytest.raises(ProviderTimeoutCallError):
        provider.generate_structured(scenario_request("provider_timeout"))
    with pytest.raises(ProviderRateLimitedCallError):
        provider.generate_structured(scenario_request("rate_limited"))
    response = provider.generate_structured(scenario_request("invalid_json"))
    assert response.provider_mode is ProviderMode.FAKE
    assert response.provider == FAKE_PROVIDER_NAME
    assert response.output is None
    assert response.parse_error


def test_fake_provider_repair_attempt_returns_valid_output() -> None:
    provider = FakeProvider()
    for scenario in ("invalid_json_once", "schema_mismatch_once"):
        payload = json.loads((FIXTURES / "provider_request.json").read_text(encoding="utf-8"))
        payload["user_payload"]["task_context"]["task_metadata"]["fake_scenario"] = scenario
        payload["user_payload"]["repair_attempt"] = 0
        first = provider.generate_structured(ProviderRequest.model_validate(payload))
        payload["user_payload"]["repair_attempt"] = 1
        payload["user_payload"]["repair_instructions"] = "Return valid JSON."
        repaired = provider.generate_structured(ProviderRequest.model_validate(payload))
        if scenario == "invalid_json_once":
            assert first.output is None and first.parse_error
        else:
            assert first.output == {"diagnosis": "Partial simulated output missing required fields."}
        assert repaired.output is not None and repaired.parse_error is None


def test_provider_request_rejects_secret_keys_and_deep_nesting() -> None:
    payload = json.loads((FIXTURES / "provider_request.json").read_text(encoding="utf-8"))
    payload["user_payload"]["api_key"] = "sk-not-allowed"
    with pytest.raises(ValidationError):
        ProviderRequest.model_validate(payload)

    deep = json.loads((FIXTURES / "provider_request.json").read_text(encoding="utf-8"))
    nested: Any = "leaf"
    for _ in range(10):
        nested = {"level": nested}
    deep["user_payload"]["deep"] = nested
    with pytest.raises(ValidationError):
        ProviderRequest.model_validate(deep)


# ------------------------------------------------------------------ live adapter
def test_live_provider_success_is_labelled_live_and_parses_usage() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        assert request.headers["authorization"].startswith("Bearer ")
        body = json.loads(request.content.decode("utf-8"))
        assert body["response_format"] == {"type": "json_object"}
        assert body["model"] == "demo-model"
        return httpx.Response(
            200,
            json=chat_completion(
                json.dumps({"title": "Valid index lesson", "status": "VERIFIED"}),
                usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            ),
        )

    provider = OpenAICompatibleProvider(
        api_key="test-key-not-real",
        base_url="https://llm.example.invalid/v1",
        model_id="demo-model",
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    desc = provider.describe()
    assert desc.mode is ProviderMode.LIVE
    assert desc.is_simulated is False
    response = provider.generate_structured(fixture_request())
    assert response.provider_mode is ProviderMode.LIVE
    assert response.adapter == "OpenAICompatibleProvider"
    assert response.output == {"title": "Valid index lesson", "status": "VERIFIED"}
    assert response.usage is not None and response.usage.total_tokens == 15
    assert response.attempts == 1


def test_live_provider_retries_rate_limit_and_server_error() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(429, headers={"Retry-After": "1"}, json={"error": "slow down"})
        return httpx.Response(200, json=chat_completion('{"ok": true}'))

    provider = OpenAICompatibleProvider(
        api_key="test-key-not-real",
        base_url="https://llm.example.invalid/v1",
        model_id="demo-model",
        max_retries=2,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    response = provider.generate_structured(fixture_request())
    assert calls["n"] == 3
    assert response.attempts == 3
    assert response.output == {"ok": True}


def test_live_provider_exhausted_rate_limit_raises_normalised_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "rate limited"})

    provider = OpenAICompatibleProvider(
        api_key="test-key-not-real",
        base_url="https://llm.example.invalid/v1",
        model_id="demo-model",
        max_retries=1,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(ProviderRateLimitedCallError) as exc:
        provider.generate_structured(fixture_request())
    assert exc.value.attempts == 2
    assert "rate limit" in exc.value.message.lower()


def test_live_provider_exhausted_server_error_raises_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="upstream exploded with secret details")

    provider = OpenAICompatibleProvider(
        api_key="test-key-not-real",
        base_url="https://llm.example.invalid/v1",
        model_id="demo-model",
        max_retries=1,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(ProviderUnavailableCallError) as exc:
        provider.generate_structured(fixture_request())
    assert "upstream exploded" not in exc.value.message


def test_live_provider_timeout_raises_timeout_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    provider = OpenAICompatibleProvider(
        api_key="test-key-not-real",
        base_url="https://llm.example.invalid/v1",
        model_id="demo-model",
        max_retries=0,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(ProviderTimeoutCallError):
        provider.generate_structured(fixture_request())


def test_live_provider_auth_failure_is_not_retried() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(401, json={"error": "bad key sk-should-not-leak"})

    provider = OpenAICompatibleProvider(
        api_key="test-key-not-real",
        base_url="https://llm.example.invalid/v1",
        model_id="demo-model",
        max_retries=3,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(ProviderAuthCallError) as exc:
        provider.generate_structured(fixture_request())
    assert calls["n"] == 1
    assert "sk-should-not-leak" not in exc.value.message


def test_live_provider_invalid_json_content_returns_parse_error_not_exception() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=chat_completion("Here you go: Authorization: Bearer supersecrettoken123"),
        )

    provider = OpenAICompatibleProvider(
        api_key="test-key-not-real",
        base_url="https://llm.example.invalid/v1",
        model_id="demo-model",
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    response = provider.generate_structured(fixture_request())
    assert response.output is None
    assert response.parse_error
    assert response.diagnostic_reference
    assert "supersecrettoken123" not in response.diagnostic_reference


def test_live_provider_bad_http_status_raises_bad_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="bad request details")

    provider = OpenAICompatibleProvider(
        api_key="test-key-not-real",
        base_url="https://llm.example.invalid/v1",
        model_id="demo-model",
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(ProviderBadResponseCallError) as exc:
        provider.generate_structured(fixture_request())
    assert exc.value.http_status == 400
    assert "bad request details" not in exc.value.message


def test_live_provider_requires_configuration() -> None:
    with pytest.raises(ProviderNotConfiguredError):
        OpenAICompatibleProvider(api_key="", base_url="https://x.invalid", model_id="m")
    with pytest.raises(ProviderNotConfiguredError):
        OpenAICompatibleProvider(api_key="k", base_url="ftp://x.invalid", model_id="m")


# ---------------------------------------------------------------------- factory
def test_factory_selects_fake_or_live_without_fallback() -> None:
    fake = build_provider(Settings.from_env({}))
    assert isinstance(fake, FakeProvider)
    live = build_provider(
        Settings.from_env(
            {
                "LLM_PROVIDER": "openai_compatible",
                "LLM_BASE_URL": "https://llm.example.invalid/v1",
                "LLM_API_KEY": "test-key-not-real",
                "LLM_MODEL": "demo-model",
            }
        )
    )
    assert isinstance(live, OpenAICompatibleProvider)


def test_factory_production_refuses_fake_provider() -> None:
    settings = Settings.from_env({"APP_ENV": "development"})
    hard_prod = Settings(
        app_env="production",
        llm_provider="fake",
        dependency_mode="live",
        allow_simulated_dependencies=False,
    )
    with pytest.raises(ProviderNotConfiguredError):
        build_provider(hard_prod)
    assert settings.llm_provider == "fake"


def test_settings_config_validation() -> None:
    assert Settings.from_env({}).provider_adapter == "FakeProvider"
    with pytest.raises(ConfigError):
        Settings.from_env({"APP_ENV": "staging"})
    with pytest.raises(ConfigError):
        Settings.from_env({"LOG_LEVEL": "NOT_A_LEVEL"})
    with pytest.raises(ConfigError):
        Settings.from_env({"LLM_PROVIDER": "not-a-provider"})
    with pytest.raises(ConfigError):
        Settings.from_env({"LLM_PROVIDER": "openai_compatible", "LLM_BASE_URL": "https://x.invalid"})
    with pytest.raises(ConfigError):
        Settings.from_env({"AGENT_MAX_TOOL_STEPS": "99"})
    with pytest.raises(ConfigError):
        Settings.from_env({"CORS_ORIGINS": "localhost:5173"})


def test_settings_production_refuses_fake_dependencies_by_default() -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({"APP_ENV": "production", "DEPENDENCY_MODE": "fake"})
    prod = Settings.from_env(
        {
            "APP_ENV": "production",
            "DEPENDENCY_MODE": "fake",
            "ALLOW_SIMULATED_DEPENDENCIES": "true",
            "LLM_PROVIDER": "openai_compatible",
            "LLM_BASE_URL": "https://llm.example.invalid/v1",
            "LLM_API_KEY": "test-key-not-real",
            "LLM_MODEL": "demo-model",
        }
    )
    assert prod.allow_simulated_dependencies is True
    assert prod.dependency_mode == "fake"


def test_settings_public_diagnostics_never_expose_secrets() -> None:
    settings = Settings.from_env(
        {
            "LLM_PROVIDER": "openai_compatible",
            "LLM_BASE_URL": "https://llm.example.invalid/v1",
            "LLM_API_KEY": "super-secret-value-123456",
            "LLM_MODEL": "demo-model",
        }
    )
    diagnostics = settings.public_diagnostics()
    serialized = json.dumps(diagnostics)
    assert "super-secret-value-123456" not in serialized
    assert "llm.example.invalid" not in serialized
    assert diagnostics["llm_api_key_configured"] is True
    assert diagnostics["llm_base_url_configured"] is True
    assert "llm_api_key" not in diagnostics


def test_local_ollama_uses_schema_and_honest_identity():
    def handler(request):
        body = json.loads(request.content)
        assert body['think'] is False
        assert request.url.path == '/api/chat'
        assert body['format']['type'] == 'object'
        assert body['options']['num_ctx'] == 8192
        return httpx.Response(200, json={'model':'qwen3.5:9b','message':{'content':'{"ok":true}'},'prompt_eval_count':20,'eval_count':5})
    provider = OpenAICompatibleProvider(api_key='ollama', base_url='http://localhost:11434/v1',
        model_id='qwen3.5:9b', local_ollama=True, transport=httpx.MockTransport(handler))
    result = provider.generate_structured(fixture_request())
    assert result.provider == 'ollama'
    assert result.adapter == 'OllamaProvider'
    assert provider.describe().is_simulated is False


@pytest.mark.parametrize("message", [None, "invalid", []])
def test_local_malformed_envelope_is_structured_error(message):
    provider = OpenAICompatibleProvider(api_key="ollama", base_url="http://localhost:11434/v1",
        model_id="qwen3.5:9b", local_ollama=True,
        transport=httpx.MockTransport(lambda request: httpx.Response(200,json={"message":message})))
    response = provider.generate_structured(fixture_request())
    assert response.output is None
    assert response.parse_error


def test_direct_route_waits_for_token_quota_without_mutating_fallback():
    calls = []
    sleeps = []
    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={'retry-after':'0'}, json={'error':'test quota'})
        return httpx.Response(200, json=chat_completion('{"ok":true}'))
    original = OpenAICompatibleProvider(api_key='test',base_url='https://example.invalid/v1',
        model_id='demo',max_retries=0,transport=httpx.MockTransport(handler),sleep_fn=sleeps.append)
    response = original.with_retry_limit(2).generate_structured(fixture_request())
    assert response.output == {'ok':True}
    assert sleeps == [15.0]
    assert original._max_retries == 0
