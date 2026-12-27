// API types mirroring the Member 1 Pydantic contracts (only fields the UI renders).

export type ProviderMode = "FAKE" | "LIVE";

export interface DependencyDescriptor {
  dependency: string;
  implementation: string;
  mode: ProviderMode;
  is_simulated: boolean;
  notes: string;
}

export interface AgentProfile {
  agent_id: string;
  name: string;
  role: string;
  description: string;
  permitted_action_ids: string[];
  provider_profile: string;
  prompt_version: string;
  profile_version: number;
  enabled: boolean;
  maximum_tool_steps: number;
  timeout_seconds: number;
  memory_policy: {
    use_starter_pack: boolean;
    retrieval_top_k: number;
    include_conditional: boolean;
    require_scope_match: boolean;
    record_experience: boolean;
    record_outcome: boolean;
  };
  created_at: string;
}

export interface AgentListResponse {
  agents: AgentProfile[];
  count: number;
}

export interface AgentStateResponse {
  agent_id: string;
  enabled: boolean;
  agent: AgentProfile;
}

export interface HealthResponse {
  status: string;
  service: string;
  app_env: string;
  provider: string;
  provider_mode: ProviderMode;
  simulated_dependencies: boolean;
  verification_policy_version: string;
}

export interface DependenciesResponse {
  service: string;
  simulated: boolean;
  dependencies: DependencyDescriptor[];
  settings: Record<string, unknown>;
}

export interface ClaimOutcomeView {
  claim_id: string;
  statement: string;
  claim_type: string;
  criticality: string;
  verdict: string | null;
  rationale: string | null;
  evidence_ids: string[];
  limitations: string[];
}

export interface StateTransitionRecord {
  from_state: string;
  to_state: string;
  at: string;
  reason: string | null;
}

export interface TraceEvent {
  event_id?: string;
  run_id?: string;
  agent_id?: string;
  task_id?: string;
  stage?: string;
  event_type?: string;
  sequence_number?: number;
  timestamp?: string;
  payload?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface RunbookComparison {
  claim_id: string | null;
  candidate_claim: string;
  runbook_claim: string;
  comparison: string;
  rationale: string;
  reference_section: string;
}

export interface GammaReview {
  summary: string;
  comparisons: Array<{
    claim_id: string | null;
    candidate_claim: string;
    runbook_claim: string;
    comparison: string;
    rationale: string;
    reference_section: string;
  }>;
  missing_preconditions: string[];
  dangerous_generalizations: string[];
  further_checks: string[];
  uncertainties: string[];
}

export interface AgentRun {
  run_id: string;
  task_id: string;
  agent_id: string;
  status: string;
  mode: string;
  agent_reported_outcome: string;
  execution_summary: string | null;
  failure: Failure | null;
  tool_results: Array<{
    action_id: string;
    status: string;
    simulated: boolean;
    summary: string;
    error_code: string | null;
    observations: string[];
  }>;
  action_requests: Array<Record<string, unknown>>;
  memory_used: {
    status: string;
    retrieved_count: number | null;
    applied_lesson_id: string | null;
    applied_lesson_version: number | null;
    starter_pack_id: string | null;
    memory_mode: ProviderMode | null;
    is_simulated: boolean | null;
  } | null;
  model_metadata: {
    provider: string;
    model_id: string;
    provider_mode: ProviderMode;
    adapter: string;
    prompt_version: string;
    request_ids: string[];
    total_model_calls: number;
    repair_attempts: number;
    latency_ms: number;
  };
  trace_events: TraceEvent[];
}

export interface Failure {
  code: string;
  stage: string;
  message: string;
  retryable: boolean;
  trace_sequence_number: number | null;
}

export interface LessonRecord {
  lesson_id: string;
  version: number;
  lifecycle_status: string;
  authority: string;
  verification_id: string | null;
  draft: Record<string, unknown>;
}

export interface ModeResult {
  mode: string;
  request_id: string;
  correlation_id: string;
  task_id: string;
  agent_id: string;
  run_id: string | null;
  idempotency_key: string;
  status: string;
  input_format: string | null;
  input_excerpt: string | null;
  extracted_lesson: {
    title: string;
    description: string;
    provenance?: Record<string, unknown>;
  } | null;
  experience: {
    experience_id: string;
    summary: string;
    visibility: string;
  } | null;
  candidate: LessonRecord | null;
  verification_report: {
    verification_id: string;
    lesson_id: string;
    lesson_version: number;
    policy_version: string;
    verifier_mode: ProviderMode;
    is_simulated: boolean;
    recommendation: { recommended_status: string; rationale: string };
    limitations: string[];
  } | null;
  verification_requested: boolean;
  verification_applied: boolean;
  lifecycle_status: string | null;
  claims: ClaimOutcomeView[];
  limitations: string[];
  runbook: { runbook_id: string; title: string; version: string; content_hash: string } | null;
  runbook_comparisons: RunbookComparison[];
  gamma_review: GammaReview | null;
  agent_run: AgentRun | null;
  agent_reported_outcome: string | null;
  memory_usage: {
    status: string;
    retrieved_count: number | null;
    applied_lesson_id: string | null;
    applied_lesson_version: number | null;
    memory_mode: ProviderMode | null;
    is_simulated: boolean | null;
  } | null;
  applied_lesson: { lesson_id: string; version: number; title: string } | null;
  outcome_feedback: { lesson_id: string; outcome: string } | null;
  trace_events: TraceEvent[];
  state_history: StateTransitionRecord[];
  simulated: boolean;
  simulation_notes: string[];
  failure: Failure | null;
  created_at: string;
}

export interface RunResponse {
  request_id: string;
  correlation_id: string;
  run_id: string;
  task_id: string;
  agent_id: string;
  mode: string;
  status: string;
  agent_reported_outcome: string;
  verification_status: string | null;
  run: AgentRun;
  mode_result: ModeResult | null;
  created_at: string;
}

export interface ErrorEnvelope {
  error: {
    code: string;
    message: string;
    retryable: boolean;
    stage: string | null;
    correlation_id: string | null;
    details: Record<string, unknown>;
  };
  correlation_id: string;
}

export interface PublicDemoBudget {
  max_concurrent: number;
  active_runs: number;
  ip_per_minute_limit: number;
  ip_per_hour_limit: number;
  global_per_minute_limit: number;
  global_per_day_limit: number;
  remaining_today: number;
}

export interface PublicDemoCatalogResponse {
  fixtures: Array<Record<string, unknown>>;
  runbooks: Array<{ runbook_id: string; title: string; [key: string]: unknown }>;
  provider: string;
  provider_mode: ProviderMode;
  simulated: boolean;
  limits: PublicDemoBudget;
}

export interface PublicDemoExperimentResponse {
  isolated_workspace: boolean;
  provider: string;
  provider_mode: ProviderMode;
  primary: ModeResult;
  evidence: Array<{ record: Record<string, unknown>; payload: Record<string, unknown> }>;
  beta: ModeResult | null;
  beta_evidence: Array<{ record: Record<string, unknown>; payload: Record<string, unknown> }>;
  transfer_decisions: Array<Record<string, unknown>>;
  contract: Record<string, unknown> | null;
  lineage: Record<string, unknown> | null;
  budget: PublicDemoBudget;
}
