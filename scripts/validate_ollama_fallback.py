"""Force hosted 429 responses, then verify REAL local inference. No cloud key is used."""
import json
from pathlib import Path
import time

import httpx
from backend.app.contracts.providers import ProviderRequest
from backend.app.evaluation.dataset import load_dataset, task_for
from backend.app.providers.fallback import LiveFallbackProvider
from backend.app.providers.response_models import RESPONSE_MODEL_BY_SCHEMA


class ForcedCloudOutage(httpx.BaseTransport):
    def __init__(self):
        self.real = httpx.HTTPTransport()
        self.hosted_attempts = 0

    def handle_request(self, request):
        if request.url.host == 'api.groq.com':
            self.hosted_attempts += 1
            return httpx.Response(429, json={'error': {'message': 'Injected test outage'}})
        return self.real.handle_request(request)

    def close(self):
        self.real.close()


def main():
    root = Path(__file__).resolve().parents[1]
    raw = json.loads((root/'backend/app/contracts/fixtures/valid/provider_request.json').read_text())
    task = task_for(load_dataset()[0].cases[0])
    raw.update(timeout_seconds=120, max_retries=0)
    raw['user_payload']['task_context'] = task.model_dump(mode='json')
    raw['user_payload']['retrieved_lessons'] = []
    request = ProviderRequest.model_validate(raw)
    transport = ForcedCloudOutage()
    start = time.monotonic()
    try:
        response = LiveFallbackProvider('injected-test-placeholder', transport=transport).generate_structured(request)
        parsed = RESPONSE_MODEL_BY_SCHEMA[request.expected_schema].model_validate(response.output)
        assert response.provider == 'ollama'
        assert response.provider_mode.value == 'LIVE'
        assert transport.hosted_attempts == 2
        assert parsed.proposed_action.fixture_id == task.fixture_id
        print(json.dumps({'passed':True,'provider':response.provider,'model':response.model_id,
                          'injected_hosted_failures':transport.hosted_attempts,
                          'seconds':round(time.monotonic()-start,2)}))
    finally:
        transport.close()


if __name__ == '__main__':
    main()
