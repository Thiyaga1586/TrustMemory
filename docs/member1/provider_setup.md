# Provider Setup & Configuration

TrustMemory separates the coding assistant used during development from the runtime LLM
provider used by the FastAPI application. Member 1 never scrapes IDE credentials and
never hardcodes any proprietary model name.

## Provider Architecture (`backend/app/providers/`)

| Module | Role |
| --- | --- |
| `base.py` | Payload compaction and secret/diagnostic redaction helpers |
| `exceptions.py` | Typed `ProviderCallError` hierarchy (timeout, rate limit, auth, bad response, unavailable, not configured) |
| `prompts.py` | Strict JSON output contracts per `StructuredOutputSchema`, untrusted-data preamble, repair instructions |
| `response_models.py` | Pydantic v2 models for structured provider responses |
| `fake_provider.py` | Deterministic offline `FakeProvider` (always labelled `ProviderMode.FAKE`) |
| `llm_provider.py` | Single live adapter: `OpenAICompatibleProvider` (`/chat/completions` JSON mode) |
| `factory.py` | `build_provider(settings)` — **no silent fallback** from live to fake |

## Environment Variables

Copy `.env.example` to `.env` (git-ignored) and configure as needed:

| Variable | Default | Notes |
| --- | --- | --- |
| `APP_ENV` | `development` | `development`, `test`, or `production` |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `DEBUG` | `false` | Boolean |
| `DEMO_MODE` | `true` | Does **not** bypass production fail-closed checks on fake verification |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated `http(s)://` origins |
| `LLM_PROVIDER` | `fake` | `fake` or `openai_compatible` (takes precedence over `AGENT_FAKE_PROVIDER`) |
| `AGENT_FAKE_PROVIDER` | `true` | Legacy alias consulted only when `LLM_PROVIDER` is unset |
| `LLM_BASE_URL` | *(empty)* | Required when `LLM_PROVIDER=openai_compatible` (`http://` or `https://`) |
| `LLM_MODEL` | *(empty)* | Required when `LLM_PROVIDER=openai_compatible` |
| `LLM_API_KEY` | *(empty)* | Required when `LLM_PROVIDER=openai_compatible`; excluded from `repr`, logs, and API responses |
| `LLM_TIMEOUT_SECONDS` | `30` | `1.0`–`120.0` |
| `LLM_MAX_RETRIES` | `2` | `0`–`4`; retries only transient failures (timeouts, HTTP 429, HTTP 5xx) |
| `LLM_TEMPERATURE` | `0.0` | `0.0`–`1.0` |
| `LLM_MAX_OUTPUT_TOKENS` | `1200` | `64`–`16000` |
| `AGENT_MAX_TOOL_STEPS` | `3` | `0`–`3` |
| `AGENT_TIMEOUT_SECONDS` | `30` | `1.0`–`300.0` |
| `DEPENDENCY_MODE` | `fake` | `fake` or `live` (live requires injected Member 2/3 adapters) |
| `ALLOW_SIMULATED_DEPENDENCIES` | `true` outside prod, `false` in prod | Required to be `true` to run fakes in `APP_ENV=production` (demo only) |
| `VERIFICATION_POLICY_VERSION` | `verification-policy-2026.1` | 1–64 chars; bound into verification reports |
| `RUN_STORE_MAX_ENTRIES` | `500` | `10`–`10000` bounded FIFO store for `GET /api/v1/tasks/{run_id}` |

## Live Provider Testing Status

No live LLM credentials (`LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`) were configured in
this environment. `OpenAICompatibleProvider` is tested offline using `httpx.MockTransport`
for HTTP 200 JSON responses, malformed JSON, timeouts, HTTP 429 rate-limit backoff,
HTTP 5xx retries, HTTP 401/403 authentication errors, and credential non-leakage.

Live provider calls have **not** been executed against a remote endpoint in this branch.

## Fail-Closed Guarantees

1. `LLM_PROVIDER=openai_compatible` without `LLM_BASE_URL`, `LLM_API_KEY`, or `LLM_MODEL`
   raises `ConfigError` at startup. There is **no fallback** to `FakeProvider`.
2. `APP_ENV=production` with `LLM_PROVIDER=fake` raises `ProviderNotConfiguredError`
   unless `ALLOW_SIMULATED_DEPENDENCIES=true`.
3. Every `ProviderResponse` carries `provider_mode` (`FAKE` or `LIVE`) and `adapter`.
4. `GET /api/v1/dependencies` exposes only boolean flags (`llm_api_key_configured`,
   `llm_base_url_configured`) — never the values themselves.

## Deterministic `FakeProvider` Scenarios

Select a scenario via `task_metadata.fake_scenario`:

`abstain`, `always_propose_action`, `analyze_table_instead`,
`compatible_lesson_retrieval`, `good_slow_query_diagnosis`, `invalid_action_spec`,
`invalid_json`, `invalid_json_once`, `missing_required_fields`, `provider_timeout`,
`rate_limited`, `runbook_contradiction`, `runbook_prompt_injection`,
`schema_mismatch_once`, `tool_failed`, `unsupported_claim`, `use_retrieved_lesson`.
