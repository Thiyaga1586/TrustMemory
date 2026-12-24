// Client for the authenticated Member 2 Memory API (/api/v1/memory).
// Errors use the shared ApiError (same ErrorResponse envelope as Member 1's API), so the
// shared ErrorBanner renders them unchanged.
import { ApiError } from "../../api";
import type { ErrorEnvelope } from "../../api";
import { buildQuery } from "./format";
import type {
  ConflictListResponse,
  ConflictResolution,
  ConflictSeverity,
  ConflictStatus,
  ConflictType,
  ConflictView,
  Whoami,
} from "./conflicts/types";
import type {
  AuditHistoryResponse,
  ExplorerResponse,
  LessonHistoryResponse,
  LessonTier,
  LessonView,
  LifecycleStatus,
  MemoryStatus,
  TrustAssessment,
} from "./types";

const MEMORY_BASE = "/api/v1/memory";
const KEY_STORAGE = "trustmemory.memory.apiKey";

// The API key lives in sessionStorage: it is scoped to this browser tab and cleared when
// the tab closes. It is only ever sent in the Authorization header, never in URLs.
export const apiKeyStore = {
  get(): string {
    try {
      return window.sessionStorage.getItem(KEY_STORAGE) ?? "";
    } catch {
      return "";
    }
  },
  set(value: string): void {
    try {
      if (value) {
        window.sessionStorage.setItem(KEY_STORAGE, value);
      } else {
        window.sessionStorage.removeItem(KEY_STORAGE);
      }
    } catch {
      // Storage unavailable (private mode): the key then lasts for this page only.
    }
  },
};

export function isAuthError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

export function isForbidden(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403;
}

async function memoryRequest<T>(
  method: "GET" | "POST",
  path: string,
  apiKey: string,
  { signal, body: payload }: { signal?: AbortSignal; body?: unknown } = {},
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${MEMORY_BASE}${path}`, {
      method,
      signal,
      body: payload === undefined ? undefined : JSON.stringify(payload),
      headers: {
        Accept: "application/json",
        ...(payload === undefined ? {} : { "Content-Type": "application/json" }),
        ...(apiKey ? { Authorization: `Bearer ${apiKey}` } : {}),
      },
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiError(
      0,
      "NETWORK_ERROR",
      "Could not reach the TrustMemory backend. Start it with uvicorn backend.app.main:app --port 8000.",
      null,
    );
  }
  const correlationHeader = response.headers.get("x-correlation-id");
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    const envelope = body as Partial<ErrorEnvelope> | null;
    if (envelope?.error && typeof envelope.error.message === "string") {
      throw new ApiError(
        response.status,
        envelope.error.code ?? "UNKNOWN_ERROR",
        envelope.error.message,
        envelope.error.correlation_id ?? envelope.correlation_id ?? correlationHeader,
        envelope.error.details ?? {},
      );
    }
    throw new ApiError(response.status, "UNKNOWN_ERROR", `Request failed with HTTP ${response.status}.`, correlationHeader);
  }
  return body as T;
}

function memoryGet<T>(path: string, apiKey: string, signal?: AbortSignal): Promise<T> {
  return memoryRequest<T>("GET", path, apiKey, { signal });
}

// Writes never send an `actor`: the server records the authenticated principal.
function memoryPost<T>(path: string, apiKey: string, body: unknown): Promise<T> {
  return memoryRequest<T>("POST", path, apiKey, { body });
}

const id = (value: string) => encodeURIComponent(value);

export interface ConflictQuery {
  status?: ConflictStatus | "";
  conflictType?: ConflictType | "";
  severity?: ConflictSeverity | "";
  currentOnly?: boolean;
  limit: number;
  offset: number;
}

export interface ExplorerQuery {
  q?: string;
  lifecycleStatus?: LifecycleStatus | "";
  memoryTier?: LessonTier | "";
  limit: number;
  offset: number;
}

export function memoryApi(apiKey: string) {
  return {
    status: (signal?: AbortSignal) => memoryGet<MemoryStatus>("/status", apiKey, signal),
    explore: (query: ExplorerQuery, signal?: AbortSignal) =>
      memoryGet<ExplorerResponse>(
        `/explorer/lessons${buildQuery({
          q: query.q?.trim(),
          lifecycle_status: query.lifecycleStatus,
          memory_tier: query.memoryTier,
          limit: query.limit,
          offset: query.offset,
        })}`,
        apiKey,
        signal,
      ),
    lesson: (lessonId: string, version: number | null, signal?: AbortSignal) =>
      memoryGet<LessonView>(`/lessons/${id(lessonId)}${buildQuery({ version })}`, apiKey, signal),
    versions: (lessonId: string, limit: number, offset: number, signal?: AbortSignal) =>
      memoryGet<LessonHistoryResponse>(`/lessons/${id(lessonId)}/versions${buildQuery({ limit, offset })}`, apiKey, signal),
    lifecycle: (lessonId: string, limit: number, beforeSeq: number | null, signal?: AbortSignal) =>
      memoryGet<AuditHistoryResponse>(
        `/lessons/${id(lessonId)}/lifecycle${buildQuery({ limit, before_seq: beforeSeq })}`,
        apiKey,
        signal,
      ),
    trust: (lessonId: string, version: number | null, signal?: AbortSignal) =>
      memoryGet<TrustAssessment>(`/lessons/${id(lessonId)}/trust${buildQuery({ version })}`, apiKey, signal),

    // ---------------------------------------------------------------- conflict review
    whoami: (signal?: AbortSignal) => memoryGet<Whoami>("/whoami", apiKey, signal),
    conflicts: (query: ConflictQuery, signal?: AbortSignal) =>
      memoryGet<ConflictListResponse>(
        `/conflicts${buildQuery({
          status: query.status,
          conflict_type: query.conflictType,
          severity: query.severity,
          current_only: query.currentOnly ? true : undefined,
          limit: query.limit,
          offset: query.offset,
        })}`,
        apiKey,
        signal,
      ),
    conflict: (conflictId: string, signal?: AbortSignal) =>
      memoryGet<ConflictView>(`/conflicts/${id(conflictId)}`, apiKey, signal),
    conflictHistory: (conflictId: string, limit: number, beforeSeq: number | null, signal?: AbortSignal) =>
      memoryGet<AuditHistoryResponse>(
        `/conflicts/${id(conflictId)}/history${buildQuery({ limit, before_seq: beforeSeq })}`,
        apiKey,
        signal,
      ),
    startReview: (conflictId: string, reason: string | null) =>
      memoryPost<ConflictView>(`/conflicts/${id(conflictId)}/review`, apiKey, { reason }),
    resolve: (conflictId: string, resolution: ConflictResolution, notes: string, expectedStatus: ConflictStatus) =>
      memoryPost<ConflictView>(`/conflicts/${id(conflictId)}/resolve`, apiKey, {
        resolution,
        notes,
        expected_status: expectedStatus,
      }),
    dismiss: (conflictId: string, notes: string, expectedStatus: ConflictStatus) =>
      memoryPost<ConflictView>(`/conflicts/${id(conflictId)}/dismiss`, apiKey, { notes, expected_status: expectedStatus }),
    reopen: (conflictId: string, reason: string) =>
      memoryPost<ConflictView>(`/conflicts/${id(conflictId)}/reopen`, apiKey, { reason }),
  };
}

export type MemoryApi = ReturnType<typeof memoryApi>;
