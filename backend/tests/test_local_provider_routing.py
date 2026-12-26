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
