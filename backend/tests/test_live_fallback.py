import httpx
import pytest

from backend.app.contracts.enums import ProviderPurpose, StructuredOutputSchema
from backend.app.contracts.providers import ProviderRequest
from backend.app.providers.exceptions import ProviderAuthCallError, ProviderRateLimitedCallError
from backend.app.providers.fallback import LiveFallbackProvider


def request():
    return ProviderRequest(request_id="req_test", agent_id="agent_alpha", purpose=ProviderPurpose.AGENT_REASONING,
        provider_profile="alpha", expected_schema=StructuredOutputSchema.AGENT_REASONING_RESPONSE,
        system_prompt="Return a structured JSON object for the requested task.", idempotency_key="test")


def test_fallback_order_and_selected_model():
    seen = []

    def transport(req):
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3.5:9b"}]})
        import json
        model = json.loads(req.content)["model"]
        seen.append(model)
        if model.startswith("openai/"):
            return httpx.Response(429)
        return httpx.Response(200, json={"model": model, "choices": [{"message": {"content": '{"ok":true}'}}]})

    provider = LiveFallbackProvider("test", transport=httpx.MockTransport(transport))
    result = provider.generate_structured(request())
    assert seen == ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen3.5:9b"]
    assert result.provider == "ollama" and result.model_id == "qwen3.5:9b"


def test_auth_failure_does_not_fall_back():
    calls = []
    def transport(req):
        calls.append(req)
        return httpx.Response(401)
    provider = LiveFallbackProvider("test", transport=httpx.MockTransport(transport))
    with pytest.raises(ProviderAuthCallError):
        provider.generate_structured(request())
    assert len(calls) == 1


def test_unavailable_local_model_reports_failure():
    def transport(req):
        return httpx.Response(200, json={"models": []}) if req.url.path == "/api/tags" else httpx.Response(429)
    provider = LiveFallbackProvider("test", transport=httpx.MockTransport(transport))
    with pytest.raises(ProviderRateLimitedCallError):
        provider.generate_structured(request())


def test_upstream_json_generation_failure_uses_secondary():
    import json
    seen = []
    def transport(req):
        model=json.loads(req.content)["model"]
        seen.append(model)
        if len(seen)==1:
            return httpx.Response(400,json={"error":{"code":"json_validate_failed"}})
        return httpx.Response(200,json={"model":model,"choices":[{"message":{"content":'{"ok":true}'}}]})
    result=LiveFallbackProvider("test",transport=httpx.MockTransport(transport)).generate_structured(request())
    assert seen==["openai/gpt-oss-120b","openai/gpt-oss-20b"]
    assert result.provider=="groq"
