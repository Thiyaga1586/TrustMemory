"""Local selection must keep shared services and specialist permissions intact."""
import httpx
import pytest
from backend.app.api.dependencies import mode_service_for
from backend.app.api.routes import providers
from backend.app.core.config import Settings
from backend.app.orchestration.dependency_container import build_container


def test_local_route_keeps_permissions_and_shared_services():
    container = build_container(Settings())
    container.registry.set_enabled('agent_alpha', False)
    service = mode_service_for(container, 'local')
    assert service.memory is container.memory
    assert service.verifier is container.verifier
    assert service.registry.get('agent_alpha').enabled is False
    assert service.registry.get('agent_gamma').permitted_action_ids == []
    assert service.registry.get('agent_alpha').timeout_seconds == 300
    assert container.registry.get('agent_alpha').timeout_seconds == 120
    assert mode_service_for(container, 'auto') is container.mode_service


@pytest.mark.parametrize('models,ready', [([{'name':'qwen3.5:9b'}],True),([],False)])
def test_installed_model_status(monkeypatch, models, ready):
    original = httpx.Client
    monkeypatch.setattr(providers.httpx, 'Client', lambda **kwargs: original(
        transport=httpx.MockTransport(lambda request: httpx.Response(200,json={'models':models}))))
    assert providers.local_status(None)['available'] is ready


def test_local_status_handles_server_outage(monkeypatch):
    original = httpx.Client
    def offline(request):
        raise httpx.ConnectError('offline')
    monkeypatch.setattr(providers.httpx, 'Client', lambda **kwargs: original(transport=httpx.MockTransport(offline)))
    assert providers.local_status(None)['available'] is False


def test_automatic_failover_keeps_hosted_chain_with_local_budget():
    from backend.app.providers.fallback import LiveFallbackProvider
    provider = LiveFallbackProvider('test-placeholder')
    container = build_container(Settings(), provider=provider)
    service = mode_service_for(container, 'auto')
    assert service.provider is provider
    assert service.registry.get('agent_alpha').timeout_seconds == 300
    assert service.memory is container.memory


def test_groq_only_route_preserves_shared_services_and_disables_fallback():
    from backend.app.providers.fallback import LiveFallbackProvider
    provider = LiveFallbackProvider('test-placeholder')
    container = build_container(Settings(), provider=provider)
    service = mode_service_for(container, 'groq')
    assert service.provider is not provider.routes[0][2]
    assert service.provider._max_retries == 2
    assert provider.routes[0][2]._max_retries == 0
    assert service.memory is container.memory
    assert service.verifier is container.verifier


def test_duplicate_extracted_claims_are_rejected_before_draft_construction():
    from backend.app.evaluation.dataset import load_dataset, draft_for, task_for
    from backend.app.providers.response_models import ExtractionResponse
    from pydantic import ValidationError
    case = load_dataset()[0].cases[0]
    draft = draft_for(case, task_for(case)).model_dump(mode='json')
    payload = {key:value for key,value in draft.items() if key in ExtractionResponse.model_fields}
    payload['claims'] = [draft['claims'][0], draft['claims'][0]]
    with pytest.raises(ValidationError, match='claim_id values must be unique'):
        ExtractionResponse.model_validate(payload)
