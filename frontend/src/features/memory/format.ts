// Pure helpers for the Knowledge Explorer (no React, no DOM): unit-tested with `node --test`.
import type { AuditEvent, FreshnessLevel, LessonScope, TrustLevel } from "./types";

export type Tone = "neutral" | "info" | "success" | "warning" | "danger" | "fake" | "live";

/** `?a=1&b=x` from a params object; null, undefined and "" are left out. */
export function buildQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === "") {
      continue;
    }
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

/** "Showing 26–50" style range for an offset page (empty pages say so). */
export function pageRange(offset: number, count: number): string {
  if (count <= 0) {
    return "No results";
  }
  return `${offset + 1}–${offset + count}`;
}

/** Offset of the previous page, never negative. */
export function previousOffset(offset: number, limit: number): number {
  return Math.max(0, offset - limit);
}

export function trustTone(level: TrustLevel | string | null | undefined): Tone {
  switch (level) {
    case "HIGH":
      return "success";
    case "MEDIUM":
      return "info";
    case "LOW":
      return "warning";
    case "UNTRUSTED":
      return "danger";
    default:
      return "neutral";
  }
}

export function freshnessTone(level: FreshnessLevel | string | null | undefined): Tone {
  switch (level) {
    case "FRESH":
      return "success";
    case "AGING":
      return "warning";
    case "STALE":
      return "danger";
    default:
      return "neutral";
  }
}

export function tierTone(tier: string | null | undefined): Tone {
  return tier === "REFERENCE" ? "info" : "neutral";
}

/** 0.734 -> "73%"; non-finite values -> "—". */
export function percent(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  return `${Math.round(value * 100)}%`;
}

export function formatScore(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  return value.toFixed(2);
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

export function formatDays(days: number | null | undefined): string {
  if (days === null || days === undefined || !Number.isFinite(days)) {
    return "—";
  }
  if (days < 1) {
    return "less than a day";
  }
  const rounded = Math.round(days);
  return `${rounded} day${rounded === 1 ? "" : "s"}`;
}

/** Human-readable database version range of a lesson scope. */
export function versionRange(scope: Pick<LessonScope, "minimum_database_version" | "maximum_database_version">): string {
  const low = scope.minimum_database_version;
  const high = scope.maximum_database_version;
  if (low && high) {
    return `${low} – ${high}`;
  }
  if (low) {
    return `≥ ${low}`;
  }
  if (high) {
    return `≤ ${high}`;
  }
  return "any version";
}

/** Action parameters other than the action name, as display strings. */
export function actionFields(action: Record<string, unknown>): Array<[string, string]> {
  return Object.entries(action)
    .filter(([key]) => key !== "action_id")
    .map(([key, value]) => [key, Array.isArray(value) ? value.join(", ") : typeof value === "object" && value !== null ? JSON.stringify(value) : String(value)]);
}

export interface LifecycleStep {
  label: string;
  detail: string;
  at?: string;
  reason?: string;
  tone: Tone;
}

function statusTone(status: string | null): Tone {
  switch (status) {
    case "VERIFIED":
      return "success";
    case "CONDITIONAL":
    case "NEEDS_REVIEW":
    case "CANDIDATE":
      return "warning";
    case "QUARANTINED":
    case "DEPRECATED":
      return "danger";
    case "VERIFYING":
      return "info";
    default:
      return "neutral";
  }
}

/** Lifecycle audit events -> timeline steps (chronological, as the API returns them). */
export function lifecycleSteps(events: AuditEvent[]): LifecycleStep[] {
  return events.map((event) => {
    const from = event.from_status ?? "—";
    const to = event.to_status ?? "—";
    return {
      label: `v${event.lesson_version ?? "?"}: ${from} → ${to}`,
      detail: `by ${event.actor}${event.correlation_id ? ` · correlation ${event.correlation_id}` : ""}`,
      at: event.occurred_at ?? undefined,
      reason: event.reason ?? undefined,
      tone: statusTone(event.to_status),
    };
  });
}

/** Merge an older page of events in front of the ones already shown, without duplicates. */
export function prependOlder(current: AuditEvent[], older: AuditEvent[]): AuditEvent[] {
  const seen = new Set(current.map((event) => event.event_seq));
  return [...older.filter((event) => !seen.has(event.event_seq)), ...current];
}

/** `#lesson=<id>&v=<n>` <-> selection, so a lesson view can be bookmarked or shared. */
export function parseSelection(hash: string): { lessonId: string; version: number | null } | null {
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const lessonId = params.get("lesson");
  if (!lessonId || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(lessonId)) {
    return null;
  }
  const raw = params.get("v");
  const version = raw && /^[1-9][0-9]{0,8}$/.test(raw) ? Number(raw) : null;
  return { lessonId, version };
}

export function selectionHash(lessonId: string | null, version: number | null): string {
  if (!lessonId) {
    return "";
  }
  return `#${buildQuery({ lesson: lessonId, v: version }).slice(1)}`;
}
