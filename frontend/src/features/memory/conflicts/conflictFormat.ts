// Pure helpers for the Conflict Review page (no React, no DOM): unit-tested with `node --test`.
import type { Tone } from "../format";
import type { ConflictResolution, ConflictSeverity, ConflictStatus, ConflictView } from "./types";

/** Server limit for reasons and resolution notes (ConflictResolveRequest / ConflictDismissRequest). */
export const NOTES_MAX = 2000;

export function severityTone(severity: ConflictSeverity | string | null | undefined): Tone {
  switch (severity) {
    case "CRITICAL":
      return "danger";
    case "HIGH":
      return "warning";
    case "MEDIUM":
      return "info";
    default:
      return "neutral";
  }
}

export function conflictStatusTone(status: ConflictStatus | string | null | undefined): Tone {
  switch (status) {
    case "OPEN":
      return "warning";
    case "UNDER_REVIEW":
      return "info";
    case "RESOLVED":
      return "success";
    case "DISMISSED":
      return "neutral";
    default:
      return "neutral";
  }
}

/** "CONTRADICTORY_CLAIMS" -> "Contradictory claims". */
export function humanize(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  const text = value.toLowerCase().replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Resolutions a reviewer can record with "Resolve" (FALSE_POSITIVE is what "Dismiss" records). */
export const RESOLUTION_OPTIONS: Array<{ value: ConflictResolution; label: string; help: string }> = [
  {
    value: "KEEP_BOTH_SCOPED",
    label: "Keep both (scoped)",
    help: "Both lessons stand; their scopes should be narrowed so they no longer overlap.",
  },
  { value: "PREFER_PRIMARY", label: "Prefer primary", help: "The primary lesson version is right; the other is not." },
  { value: "PREFER_OTHER", label: "Prefer other", help: "The other lesson version is right; the primary is not." },
  {
    value: "MERGE_INTO_NEW_VERSION",
    label: "Merge into new version",
    help: "The lessons should be combined into a new lesson version.",
  },
  { value: "QUARANTINE_BOTH", label: "Quarantine both", help: "Neither lesson should be used until re-verified." },
  { value: "DEPRECATE_PRIMARY", label: "Deprecate primary", help: "The primary lesson version should be retired." },
];

export type ReviewAction = "review" | "resolve" | "dismiss" | "reopen";

/**
 * Actions the server accepts from `status` (CONFLICT_TRANSITIONS in conflicts/repository.py):
 * OPEN -> UNDER_REVIEW | RESOLVED | DISMISSED; UNDER_REVIEW -> OPEN | RESOLVED | DISMISSED;
 * RESOLVED | DISMISSED -> OPEN. Nothing is offered without the conflict_reviewer permission.
 */
export function allowedActions(status: ConflictStatus, canReview: boolean): ReviewAction[] {
  if (!canReview) {
    return [];
  }
  switch (status) {
    case "OPEN":
      return ["review", "resolve", "dismiss"];
    case "UNDER_REVIEW":
      return ["resolve", "dismiss", "reopen"];
    case "RESOLVED":
    case "DISMISSED":
      return ["reopen"];
    default:
      return [];
  }
}

export function actionLabel(action: ReviewAction, status: ConflictStatus): string {
  switch (action) {
    case "review":
      return "Start review";
    case "resolve":
      return "Resolve";
    case "dismiss":
      return "Dismiss as false positive";
    case "reopen":
      return status === "UNDER_REVIEW" ? "Return to open" : "Reopen";
  }
}

/** Which text the action needs: notes (resolve, dismiss), a reason (reopen), or an optional reason (review). */
export function textRequirement(action: ReviewAction): { label: string; required: boolean } {
  switch (action) {
    case "resolve":
      return { label: "Resolution notes", required: true };
    case "dismiss":
      return { label: "Why this is not a real conflict", required: true };
    case "reopen":
      return { label: "Reason for reopening", required: true };
    case "review":
      return { label: "Note (optional)", required: false };
  }
}

/** Error message for the action's text field, or null when it can be submitted. */
export function validateText(text: string, required: boolean): string | null {
  const trimmed = text.trim();
  if (required && trimmed.length === 0) {
    return "Please enter a note: it is stored with the decision in the audit log.";
  }
  if (trimmed.length > NOTES_MAX) {
    return `Notes must be at most ${NOTES_MAX} characters (currently ${trimmed.length}).`;
  }
  return null;
}

export interface ConflictSide {
  role: "primary" | "other";
  lessonId: string;
  version: number;
}

/** The lesson versions a conflict binds: primary first, then the other one (if any). */
export function conflictSides(conflict: Pick<ConflictView, "lesson_id" | "lesson_version" | "other_lesson_id" | "other_lesson_version">): ConflictSide[] {
  const sides: ConflictSide[] = [{ role: "primary", lessonId: conflict.lesson_id, version: conflict.lesson_version }];
  if (conflict.other_lesson_id && conflict.other_lesson_version) {
    sides.push({ role: "other", lessonId: conflict.other_lesson_id, version: conflict.other_lesson_version });
  }
  return sides;
}

// ------------------------------------------------------------------ evidence
export interface ClaimPair {
  claimId: string;
  otherClaimId: string;
  claimType: string;
  criticality: string[];
  axes: string[];
  similarity: number | null;
  statement: string;
  otherStatement: string;
}

export interface EffectPair {
  effect: string;
  otherEffect: string;
  axes: string[];
  similarity: number | null;
}

export interface ParsedEvidence {
  claimPairs: ClaimPair[];
  effectPairs: EffectPair[];
  action: Record<string, unknown> | null;
  scope: Record<string, unknown> | null;
  contentSimilarity: number | null;
  verifiedLesson: Record<string, unknown> | null;
  contradictedLesson: Record<string, unknown> | null;
  outcomeCounts: Record<string, number> | null;
  failureFeedbackIds: string[];
  positiveFeedbackIds: string[];
  /** Keys this page does not render specially (still shown, as JSON). */
  other: Record<string, unknown>;
}

const KNOWN_KEYS = new Set([
  "lessons",
  "claim_pairs",
  "effect_pairs",
  "action",
  "scope",
  "content_similarity",
  "verified_lesson",
  "contradicted_lesson",
  "outcome_counts",
  "failure_feedback_ids",
  "positive_feedback_ids",
]);

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const str = (value: unknown): string => (typeof value === "string" ? value : value === null || value === undefined ? "" : String(value));
const strings = (value: unknown): string[] => (Array.isArray(value) ? value.map(str) : []);
const num = (value: unknown): number | null => (typeof value === "number" && Number.isFinite(value) ? value : null);

/**
 * Evidence is free-form JSON written by the detectors (conflicts/detection.py). Parse it
 * defensively: malformed or unknown parts never break the page, they fall into `other`.
 */
export function parseEvidence(evidence: unknown): ParsedEvidence {
  const data = isRecord(evidence) ? evidence : {};
  const counts = isRecord(data.outcome_counts)
    ? Object.fromEntries(Object.entries(data.outcome_counts).filter(([, n]) => typeof n === "number")) as Record<string, number>
    : null;
  return {
    claimPairs: (Array.isArray(data.claim_pairs) ? data.claim_pairs : []).filter(isRecord).map((pair) => ({
      claimId: str(pair.claim_id),
      otherClaimId: str(pair.other_claim_id),
      claimType: str(pair.claim_type),
      criticality: strings(pair.criticality),
      axes: strings(pair.opposing_axes),
      similarity: num(pair.subject_similarity),
      statement: str(pair.statement),
      otherStatement: str(pair.other_statement),
    })),
    effectPairs: (Array.isArray(data.effect_pairs) ? data.effect_pairs : []).filter(isRecord).map((pair) => ({
      effect: str(pair.effect),
      otherEffect: str(pair.other_effect),
      axes: strings(pair.opposing_axes),
      similarity: num(pair.subject_similarity),
    })),
    action: isRecord(data.action) ? data.action : null,
    scope: isRecord(data.scope) ? data.scope : null,
    contentSimilarity: num(data.content_similarity),
    verifiedLesson: isRecord(data.verified_lesson) ? data.verified_lesson : null,
    contradictedLesson: isRecord(data.contradicted_lesson) ? data.contradicted_lesson : null,
    outcomeCounts: counts,
    failureFeedbackIds: strings(data.failure_feedback_ids),
    positiveFeedbackIds: strings(data.positive_feedback_ids),
    other: Object.fromEntries(Object.entries(data).filter(([key]) => !KNOWN_KEYS.has(key))),
  };
}

/** Display a detector record such as `action` or `scope` as label/value rows (empty values left out). */
export function recordRows(record: Record<string, unknown> | null): Array<[string, string]> {
  if (!record) {
    return [];
  }
  return Object.entries(record)
    .filter(([, value]) => value !== null && value !== undefined && value !== "" && !(Array.isArray(value) && value.length === 0))
    .map(([key, value]) => [humanize(key), Array.isArray(value) ? value.map(str).join(", ") : isRecord(value) ? JSON.stringify(value) : str(value)]);
}

// ------------------------------------------------------------------ URL selection
const ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;

/** `#conflict=<id>` -> id (validated), so a conflict under review can be bookmarked or shared. */
export function parseConflictSelection(hash: string): string | null {
  const value = new URLSearchParams(hash.replace(/^#/, "")).get("conflict");
  return value && ID_PATTERN.test(value) ? value : null;
}

export function conflictHash(conflictId: string | null): string {
  return conflictId ? `#conflict=${encodeURIComponent(conflictId)}` : "";
}
