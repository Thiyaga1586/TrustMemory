"""Structured model response models. Every provider output is validated against these."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, model_validator

from backend.app.contracts.actions import ActionProposal, ActionSpec
from backend.app.contracts.base import Identifier, ShortText, StrictModel
from backend.app.contracts.enums import (
    AgentReportedOutcome,
    ClaimVerdict,
    FaultType,
    StructuredOutputSchema,
)
from backend.app.contracts.lessons import LessonClaim, LessonScope
from backend.app.contracts.verification import GammaClaimReview, GammaReview

ClaimText = Annotated[str, Field(min_length=8, max_length=400)]


class AgentReasoningResponse(StrictModel):
    """Structured response for the first reasoning step of any agent profile."""

    diagnosis: str = Field(min_length=5, max_length=1000)
    fault_type: FaultType
    reasoning_summary: str = Field(min_length=5, max_length=1500)
    proposed_action: ActionSpec | None = None
    preconditions: list[ShortText] = Field(default_factory=list, max_length=8)
    expected_effects: list[ShortText] = Field(default_factory=list, max_length=8)
    uncertainties: list[ShortText] = Field(default_factory=list, max_length=8)
    claims: list[ClaimText] = Field(default_factory=list, max_length=8)
    abstain: bool = False

    @model_validator(mode="after")
    def _validate(self) -> "AgentReasoningResponse":
        if self.abstain and self.proposed_action is not None:
            raise ValueError("an abstaining response must not propose an action")
        if not self.abstain and self.proposed_action is None and not self.claims:
            raise ValueError("a non-abstaining response must propose an action or state at least one claim")
        return self


class AgentFinalResponse(StrictModel):
    """Structured interpretation of actual tool results; may request one follow-up action."""

    observed_outcome: AgentReportedOutcome
    interpretation: str = Field(min_length=5, max_length=1500)
    residual_uncertainties: list[ShortText] = Field(default_factory=list, max_length=8)
    follow_up_action: ActionSpec | None = None
    additional_claims: list[ClaimText] = Field(default_factory=list, max_length=6)
    abstain: bool = False

    @model_validator(mode="after")
    def _validate(self) -> "AgentFinalResponse":
        if self.abstain and self.follow_up_action is not None:
            raise ValueError("an abstaining response must not request a follow-up action")
        if self.observed_outcome is AgentReportedOutcome.SUCCESS and self.abstain:
            raise ValueError("an abstaining response cannot claim SUCCESS")
        return self


class ExtractionResponse(StrictModel):
    """Structured extraction of a lesson draft from raw untrusted text.

    When ``abstain`` is true the model declined to extract a lesson because the source
    does not support one; the runtime then fails safely with EXTRACTION_ERROR.
    """

    abstain: bool = False
    title: str | None = Field(default=None, min_length=5, max_length=160)
    description: str | None = Field(default=None, min_length=10, max_length=2000)
    fault_type: FaultType | None = None
    scope: LessonScope | None = None
    preconditions: list[ShortText] = Field(default_factory=list, max_length=10)
    avoid_when: list[ShortText] = Field(default_factory=list, max_length=10)
    action: ActionSpec | None = None
    expected_effects: list[ShortText] = Field(default_factory=list, max_length=10)
    claims: list[LessonClaim] = Field(default_factory=list, max_length=12)
    uncertainties: list[ShortText] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _validate(self) -> "ExtractionResponse":
        if self.abstain:
            if self.action is not None or self.claims:
                raise ValueError("an abstaining extraction must not include an action or claims")
            return self
        missing = [
            name
            for name in ("title", "description", "fault_type", "scope", "action")
            if getattr(self, name) is None
        ]
        if missing:
            raise ValueError(f"non-abstaining extraction is missing required fields: {', '.join(missing)}")
        claim_ids = [claim.claim_id for claim in self.claims]
        if len(claim_ids) != len(set(claim_ids)):
            raise ValueError("claim_id values must be unique within a lesson")
        if not self.expected_effects:
            raise ValueError("non-abstaining extraction requires expected_effects")
        if not self.claims:
            raise ValueError("non-abstaining extraction requires at least one atomic claim")
        return self


class ClaimExtractionResponse(StrictModel):
    claims: list[LessonClaim] = Field(min_length=1, max_length=12)
    uncertainties: list[ShortText] = Field(default_factory=list, max_length=10)


#: Structured names used by provider responses map to the shared contract models.
RunbookClaimReview = GammaClaimReview
RunbookReviewResponse = GammaReview


RESPONSE_MODEL_BY_SCHEMA: dict[StructuredOutputSchema, type[StrictModel]] = {
    StructuredOutputSchema.AGENT_REASONING_RESPONSE: AgentReasoningResponse,
    StructuredOutputSchema.RESULT_INTERPRETATION_RESPONSE: AgentFinalResponse,
    StructuredOutputSchema.EXTRACTION_RESPONSE: ExtractionResponse,
    StructuredOutputSchema.RUNBOOK_REVIEW_RESPONSE: RunbookReviewResponse,
    StructuredOutputSchema.ACTION_PROPOSAL: ActionProposal,
}


class InvalidModelOutputDetail(StrictModel):
    """Diagnostic detail for a rejected model output; contains no raw secret material."""

    schema_name: str
    errors: list[str] = Field(min_length=1, max_length=12)
    diagnostic_reference: str | None = Field(default=None, max_length=1200)


__all__ = [
    "ActionProposal",
    "AgentFinalResponse",
    "AgentReasoningResponse",
    "ClaimExtractionResponse",
    "ExtractionResponse",
    "InvalidModelOutputDetail",
    "RESPONSE_MODEL_BY_SCHEMA",
    "RunbookClaimReview",
    "RunbookReviewResponse",
]
