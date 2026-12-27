// Conflict Review shapes of the Member 2 Memory API (backend: memory/api/schemas.py).

export type ConflictStatus = "OPEN" | "UNDER_REVIEW" | "RESOLVED" | "DISMISSED";
export const CONFLICT_STATUSES: ConflictStatus[] = ["OPEN", "UNDER_REVIEW", "RESOLVED", "DISMISSED"];

export type ConflictType =
  | "CONTRADICTORY_CLAIMS"
  | "CONTRADICTORY_ACTIONS"
  | "OVERLAPPING_SCOPE"
  | "DUPLICATE_LESSON"
  | "OUTCOME_CONTRADICTION"
  | "VERIFICATION_DISAGREEMENT";
export const CONFLICT_TYPES: ConflictType[] = [
  "CONTRADICTORY_CLAIMS",
  "CONTRADICTORY_ACTIONS",
  "DUPLICATE_LESSON",
  "OUTCOME_CONTRADICTION",
  "VERIFICATION_DISAGREEMENT",
  "OVERLAPPING_SCOPE",
];

export type ConflictSeverity = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
export const CONFLICT_SEVERITIES: ConflictSeverity[] = ["CRITICAL", "HIGH", "MEDIUM", "LOW"];

export type ConflictResolution =
  | "KEEP_BOTH_SCOPED"
  | "PREFER_PRIMARY"
  | "PREFER_OTHER"
  | "MERGE_INTO_NEW_VERSION"
  | "QUARANTINE_BOTH"
  | "DEPRECATE_PRIMARY"
  | "FALSE_POSITIVE";

export interface AffectedVersion {
  lesson_id: string;
  version: number;
}

export interface ConflictView {
  conflict_id: string;
  conflict_type: ConflictType;
  status: ConflictStatus;
  severity: ConflictSeverity;
  lesson_id: string;
  lesson_version: number;
  other_lesson_id: string | null;
  other_lesson_version: number | null;
  affected_versions: AffectedVersion[];
  is_current: boolean;
  description: string;
  evidence: Record<string, unknown>;
  detected_by: string;
  detected_at: string;
  updated_at: string;
  resolution: ConflictResolution | null;
  resolution_notes: string | null;
  resolved_by: string | null;
  resolved_at: string | null;
}

export interface ConflictListResponse {
  conflicts: ConflictView[];
  count: number;
  limit: number;
  offset: number;
  has_more: boolean;
  next_offset: number | null;
}

export interface Whoami {
  principal_id: string;
  roles: string[];
  agent_id: string | null;
  auth_mode: string;
  permissions: Record<string, boolean>;
}
