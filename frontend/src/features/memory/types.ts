// Response shapes of the Member 2 Memory API (/api/v1/memory) used by the Knowledge Explorer.
// Only the fields the UI reads are typed; the backend models are the source of truth.

export type LifecycleStatus =
  | "CANDIDATE"
  | "VERIFYING"
  | "VERIFIED"
  | "CONDITIONAL"
  | "NEEDS_REVIEW"
  | "QUARANTINED"
  | "DEPRECATED";

export const LIFECYCLE_STATUSES: LifecycleStatus[] = [
  "CANDIDATE",
  "VERIFYING",
  "VERIFIED",
  "CONDITIONAL",
  "NEEDS_REVIEW",
  "QUARANTINED",
  "DEPRECATED",
];

export type LessonTier = "SHARED" | "REFERENCE";
export const LESSON_TIERS: LessonTier[] = ["SHARED", "REFERENCE"];

export interface LessonClaim {
  claim_id: string;
  statement: string;
  claim_type: string;
  criticality: string;
  expected_observation: string;
  required_fixture_conditions: string[];
  required_evidence_types: string[];
}

export interface LessonScope {
  database_engine: string;
  minimum_database_version?: string | null;
  maximum_database_version?: string | null;
  fault_type: string;
  workload_profile: string;
  query_pattern: string;
  table_size_band: string;
  required_conditions: string[];
  avoid_conditions: string[];
}

export interface Provenance {
  source_agent_id: string;
  source_run_id: string;
  source_task_id: string;
  source_type: string;
  source_reference: string;
  created_at: string;
  prompt_version: string;
  provider: string;
  model_id: string;
  execution_trace_reference: string;
}

export interface ReferenceEvidence {
  evidence_id: string;
  evidence_type: string;
  reference: string;
  description: string;
}

export interface LessonDraft {
  title: string;
  description: string;
  fault_type: string;
  scope: LessonScope;
  preconditions: string[];
  avoid_when: string[];
  action: Record<string, unknown> & { action_id: string };
  expected_effects: string[];
  claims: LessonClaim[];
  provenance: Provenance;
  reference_evidence: ReferenceEvidence[];
}

export interface MemoryLessonRecord {
  lesson_id: string;
  version: number;
  lifecycle_status: LifecycleStatus;
  draft: LessonDraft;
  created_at: string;
  updated_at: string;
  verification_id: string | null;
  verification_policy_version: string | null;
}

export interface LessonView {
  record: MemoryLessonRecord;
  memory_tier: LessonTier;
}

export interface LessonHit extends LessonView {
  score: number | null;
}

export interface OffsetPage {
  count: number;
  limit: number;
  offset: number;
  has_more: boolean;
  next_offset: number | null;
}

export interface ExplorerResponse extends OffsetPage {
  query: string | null;
  lessons: LessonHit[];
}

export interface LessonHistoryResponse extends OffsetPage {
  lesson_id: string;
  versions: MemoryLessonRecord[];
  total: number;
}

export interface AuditEvent {
  event_seq: number;
  event_id: string;
  event_type: string;
  entity_type: string;
  entity_id: string;
  lesson_id: string | null;
  lesson_version: number | null;
  from_status: LifecycleStatus | null;
  to_status: LifecycleStatus | null;
  actor: string;
  reason: string | null;
  details: Record<string, unknown>;
  correlation_id: string | null;
  occurred_at: string | null;
}

export interface AuditHistoryResponse {
  entity_type: string | null;
  entity_id: string;
  events: AuditEvent[];
  count: number;
  limit: number | null;
  before_seq: number | null;
  has_more: boolean;
  next_before_seq: number | null;
}

export type TrustLevel = "HIGH" | "MEDIUM" | "LOW" | "UNTRUSTED";
export type FreshnessLevel = "FRESH" | "AGING" | "STALE";

export interface TrustAssessment {
  lesson_id: string;
  version: number;
  lifecycle_status: LifecycleStatus;
  policy_version: string;
  assessed_at: string;
  trust_level: TrustLevel;
  trust_score: number;
  effective_score: number;
  freshness: number;
  freshness_level: FreshnessLevel;
  freshness_anchor: string;
  evidence_age_days: number;
  components: { verification: number; provenance: number; outcome: number; lifecycle_cap: number };
  outcomes: { counts: Record<string, number>; evidence_weight: number; distinct_agents: number };
  verification_id: string | null;
  simulated_verification: boolean;
  missing_evidence: string[];
  reasons: string[];
}

export interface MemoryStatus {
  service: string;
  memory_mode: string;
  sqlite_version: string;
  schema_version: number;
  latest_schema_version: number;
  schema_up_to_date: boolean;
  fts5_available: boolean;
  search_index: { in_sync: boolean; indexed_rows: number; lesson_versions: number };
  verification_policy_version: string;
  trust_policy_version: string;
}
