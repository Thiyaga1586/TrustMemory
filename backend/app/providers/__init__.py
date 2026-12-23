"""Model provider abstraction and adapters."""

from .base import parse_json_object, redact_diagnostic
from .exceptions import (
    ProviderAuthCallError,
    ProviderBadResponseCallError,
    ProviderCallError,
    ProviderNotConfiguredError,
    ProviderRateLimitedCallError,
    ProviderTimeoutCallError,
    ProviderUnavailableCallError,
)
from .factory import build_provider
from .fake_provider import FAKE_ADAPTER, FAKE_MODEL_ID, FAKE_PROVIDER_NAME, FakeProvider, SCENARIOS
from .llm_provider import ADAPTER_NAME as LIVE_ADAPTER_NAME, OpenAICompatibleProvider, PROVIDER_NAME
from .response_models import (
    ActionProposal,
    AgentFinalResponse,
    AgentReasoningResponse,
    ClaimExtractionResponse,
    ExtractionResponse,
    InvalidModelOutputDetail,
    RESPONSE_MODEL_BY_SCHEMA,
    RunbookClaimReview,
    RunbookReviewResponse,
)

__all__ = [
    "ActionProposal",
    "AgentFinalResponse",
    "AgentReasoningResponse",
    "ClaimExtractionResponse",
    "ExtractionResponse",
    "FAKE_ADAPTER",
    "FAKE_MODEL_ID",
    "FAKE_PROVIDER_NAME",
    "FakeProvider",
    "InvalidModelOutputDetail",
    "LIVE_ADAPTER_NAME",
    "OpenAICompatibleProvider",
    "PROVIDER_NAME",
    "ProviderAuthCallError",
    "ProviderBadResponseCallError",
    "ProviderCallError",
    "ProviderNotConfiguredError",
    "ProviderRateLimitedCallError",
    "ProviderTimeoutCallError",
    "ProviderUnavailableCallError",
    "RESPONSE_MODEL_BY_SCHEMA",
    "RunbookClaimReview",
    "RunbookReviewResponse",
    "SCENARIOS",
    "build_provider",
    "parse_json_object",
    "redact_diagnostic",
]
