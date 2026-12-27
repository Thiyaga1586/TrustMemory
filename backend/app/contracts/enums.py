"""Canonical enumerations shared by every TrustMemory member."""

from __future__ import annotations

from enum import Enum


class FaultType(str, Enum):
    """Database fault categories agreed by all members."""

    SLOW_QUERY = "SLOW_QUERY"
    STALE_STATISTICS = "STALE_STATISTICS"
    LOCK_CONTENTION = "LOCK_CONTENTION"
    REPEATED_SAFE_READS = "REPEATED_SAFE_READS"


class WorkloadProfile(str, Enum):
    READ_HEAVY = "READ_HEAVY"
    WRITE_HEAVY = "WRITE_HEAVY"
    MIXED = "MIXED"
    UNKNOWN = "UNKNOWN"


class DatabaseEngine(str, Enum):
    POSTGRESQL = "POSTGRESQL"
    MYSQL = "MYSQL"
    SQLITE = "SQLITE"
    SQLSERVER = "SQLSERVER"
    ORACLE = "ORACLE"
    UNKNOWN = "UNKNOWN"


class TableSizeBand(str, Enum):
    SMALL = "SMALL"
    MEDIUM = "MEDIUM"
    LARGE = "LARGE"
    VERY_LARGE = "VERY_LARGE"
    UNKNOWN = "UNKNOWN"


class LessonLifecycleStatus(str, Enum):
    """Authoritative lifecycle status of a lesson.

    AUTHORITY: Member 2 (collective memory) only. Member 1 may read this value,
    echo it in API responses, and display it in the UI, but must never assign
    final statuses (VERIFIED, CONDITIONAL, QUARANTINED, DEPRECATED, ...).
    """

    CANDIDATE = "CANDIDATE"
    VERIFYING = "VERIFYING"
    VERIFIED = "VERIFIED"
    CONDITIONAL = "CONDITIONAL"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    QUARANTINED = "QUARANTINED"
    DEPRECATED = "DEPRECATED"


FINAL_LIFECYCLE_STATUSES: frozenset[LessonLifecycleStatus] = frozenset(
    {
        LessonLifecycleStatus.VERIFIED,
        LessonLifecycleStatus.CONDITIONAL,
        LessonLifecycleStatus.NEEDS_REVIEW,
        LessonLifecycleStatus.QUARANTINED,
        LessonLifecycleStatus.DEPRECATED,
    }
)


class AgentRunStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"
    CANCELLED = "CANCELLED"


class AgentRole(str, Enum):
    DATABASE_DIAGNOSTICS = "DATABASE_DIAGNOSTICS"
    DATABASE_OPTIMIZATION = "DATABASE_OPTIMIZATION"
    RUNBOOK_ADVERSARIAL_REVIEW = "RUNBOOK_ADVERSARIAL_REVIEW"


class AgentStage(str, Enum):
    """Stage attached to trace events, runs and failures."""

    RECEIVED = "RECEIVED"
    CONTEXT_VALIDATION = "CONTEXT_VALIDATION"
    MEMORY_RETRIEVAL = "MEMORY_RETRIEVAL"
    PROMPT_BUILD = "PROMPT_BUILD"
    MODEL_REASONING = "MODEL_REASONING"
    ACTION_VALIDATION = "ACTION_VALIDATION"
    ACTION_EXECUTION = "ACTION_EXECUTION"
    RESULT_INTERPRETATION = "RESULT_INTERPRETATION"
    EXPERIENCE_EXTRACTION = "EXPERIENCE_EXTRACTION"
    LESSON_EXTRACTION = "LESSON_EXTRACTION"
    PUBLICATION = "PUBLICATION"
    VERIFICATION = "VERIFICATION"
    OUTCOME = "OUTCOME"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class TraceEventType(str, Enum):
    RUN_RECEIVED = "RUN_RECEIVED"
    CONTEXT_VALIDATED = "CONTEXT_VALIDATED"
    STARTER_PACK_LOADED = "STARTER_PACK_LOADED"
    MEMORY_REQUESTED = "MEMORY_REQUESTED"
    MEMORY_RETRIEVED = "MEMORY_RETRIEVED"
    NO_MEMORY_AVAILABLE = "NO_MEMORY_AVAILABLE"
    AGENT_PROMPT_BUILT = "AGENT_PROMPT_BUILT"
    MODEL_REQUESTED = "MODEL_REQUESTED"
    MODEL_RESPONSE_RECEIVED = "MODEL_RESPONSE_RECEIVED"
    MODEL_RESPONSE_REJECTED = "MODEL_RESPONSE_REJECTED"
    ACTION_PROPOSED = "ACTION_PROPOSED"
    ACTION_VALIDATED = "ACTION_VALIDATED"
    ACTION_REJECTED = "ACTION_REJECTED"
    ACTION_EXECUTION_REQUESTED = "ACTION_EXECUTION_REQUESTED"
    ACTION_EXECUTION_COMPLETED = "ACTION_EXECUTION_COMPLETED"
    ACTION_EXECUTION_FAILED = "ACTION_EXECUTION_FAILED"
    TRACE_RECORDED = "TRACE_RECORDED"
    EXPERIENCE_EXTRACTED = "EXPERIENCE_EXTRACTED"
    LESSON_DRAFT_CREATED = "LESSON_DRAFT_CREATED"
    CANDIDATE_PUBLISHED = "CANDIDATE_PUBLISHED"
    VERIFICATION_REQUESTED = "VERIFICATION_REQUESTED"
    VERIFICATION_RECEIVED = "VERIFICATION_RECEIVED"
    VERIFICATION_APPLIED = "VERIFICATION_APPLIED"
    OUTCOME_RECORDED = "OUTCOME_RECORDED"
    RUN_COMPLETED = "RUN_COMPLETED"
    RUN_FAILED = "RUN_FAILED"
    RUN_CANCELLED = "RUN_CANCELLED"


class ExecutionMode(str, Enum):
    MODE_1_VERIFY_LESSON = "MODE_1_VERIFY_LESSON"
    MODE_2_SOLVE_AND_VERIFY = "MODE_2_SOLVE_AND_VERIFY"
    MODE_3_RUNBOOK_VERIFY = "MODE_3_RUNBOOK_VERIFY"


class Visibility(str, Enum):
    """Experience visibility. Single value by design: private episodic memory only.

    There is deliberately no agent-controlled value that maps to shared memory.
    Sharing only happens through ``LessonDraft`` -> ``MemoryPort.publish_candidate``
    and the collective-memory lifecycle owned by Member 2.
    """

    PRIVATE = "PRIVATE"


class ClaimType(str, Enum):
    PERFORMANCE = "PERFORMANCE"
    CORRECTNESS = "CORRECTNESS"
    SAFETY = "SAFETY"
    SCOPE = "SCOPE"


class ClaimCriticality(str, Enum):
    CRITICAL = "CRITICAL"
    IMPORTANT = "IMPORTANT"
    INFORMATIONAL = "INFORMATIONAL"


class ClaimVerdict(str, Enum):
    SUPPORTED = "SUPPORTED"
    CONTRADICTED = "CONTRADICTED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class EvidenceType(str, Enum):
    EXECUTION_TRACE = "EXECUTION_TRACE"
    TOOL_RESULT = "TOOL_RESULT"
    SANDBOX_RUN = "SANDBOX_RUN"
    FIXTURE_OBSERVATION = "FIXTURE_OBSERVATION"
    RUNBOOK_REFERENCE = "RUNBOOK_REFERENCE"
    SCHEMA_VALIDATION = "SCHEMA_VALIDATION"


class AgentReportedOutcome(str, Enum):
    """The agent's own claim about its work. Never independent verification."""

    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    FAILURE = "FAILURE"
    ABSTAINED = "ABSTAINED"
    UNKNOWN = "UNKNOWN"


class OutcomeType(str, Enum):
    """Measured downstream outcome reported back to collective memory."""

    IMPROVED = "IMPROVED"
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    FAILURE = "FAILURE"
    INCONCLUSIVE = "INCONCLUSIVE"


class LifecycleRecommendation(str, Enum):
    """What the verifier recommends. The authoritative status still belongs to Member 2."""

    VERIFIED = "VERIFIED"
    CONDITIONAL = "CONDITIONAL"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    QUARANTINED = "QUARANTINED"


class SourceType(str, Enum):
    AGENT_RUN = "AGENT_RUN"
    EXTERNAL_CONVERSATION = "EXTERNAL_CONVERSATION"
    EXTERNAL_EXECUTION_TRACE = "EXTERNAL_EXECUTION_TRACE"
    STRUCTURED_LESSON = "STRUCTURED_LESSON"
    RUNBOOK_REVIEW = "RUNBOOK_REVIEW"


class ScopeMatchLevel(str, Enum):
    COMPATIBLE = "COMPATIBLE"
    PARTIAL = "PARTIAL"
    INCOMPATIBLE = "INCOMPATIBLE"
    UNKNOWN = "UNKNOWN"


class ProviderMode(str, Enum):
    """Labels where a response came from.

    FAKE means simulated / deterministic test adapter output and must be presented
    as such. LIVE means a configured live provider or live dependency was used.
    """

    LIVE = "LIVE"
    FAKE = "FAKE"


class ProviderPurpose(str, Enum):
    AGENT_REASONING = "AGENT_REASONING"
    RESULT_INTERPRETATION = "RESULT_INTERPRETATION"
    TEXT_EXTRACTION = "TEXT_EXTRACTION"
    RUNBOOK_REVIEW = "RUNBOOK_REVIEW"


class ActionName(str, Enum):
    """Allow-listed action IDs. There is no generic 'execute_sql' action."""

    CREATE_INDEX = "create_index"
    ANALYZE_TABLE = "analyze_table"
    RETRY_WITH_BACKOFF = "retry_with_backoff"
    CACHE_READ_QUERY = "cache_read_query"


class StructuredOutputSchema(str, Enum):
    AGENT_REASONING_RESPONSE = "AgentReasoningResponse"
    RESULT_INTERPRETATION_RESPONSE = "AgentFinalResponse"
    EXTRACTION_RESPONSE = "ExtractionResponse"
    RUNBOOK_REVIEW_RESPONSE = "RunbookReviewResponse"
    ACTION_PROPOSAL = "ActionProposal"


class ToolExecutionStatus(str, Enum):
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"
    REJECTED = "REJECTED"


class MemoryUsageStatus(str, Enum):
    """How collective memory influenced an agent run."""

    NOT_REQUESTED = "NOT_REQUESTED"
    EMPTY = "EMPTY"
    RETRIEVED_NOT_APPLIED = "RETRIEVED_NOT_APPLIED"
    APPLIED = "APPLIED"


class ModeResultStatus(str, Enum):
    COMPLETED = "COMPLETED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    FAILED = "FAILED"


class ApiErrorCategory(str, Enum):
    VALIDATION = "VALIDATION"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    PERMISSION = "PERMISSION"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    TIMEOUT = "TIMEOUT"
    RATE_LIMITED = "RATE_LIMITED"
    UPSTREAM = "UPSTREAM"
    INTERNAL = "INTERNAL"
