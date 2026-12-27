import type {
  AgentListResponse,
  AgentStateResponse,
  DependenciesResponse,
  ErrorEnvelope,
  HealthResponse,
  ModeResult,
  PublicDemoCatalogResponse,
  PublicDemoExperimentResponse,
  RunResponse,
} from "./types";

const API_BASE = "/api/v1";
function authHeader(): Record<string,string> { try { const key = sessionStorage.getItem("trustmemory.memory.apiKey"); return key ? {Authorization: `Bearer ${key}`} : {}; } catch {return {};}}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly correlationId: string | null;
  readonly details: Record<string, unknown>;

  constructor(status: number, code: string, message: string, correlationId: string | null, details: Record<string, unknown> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.correlationId = correlationId;
    this.details = details;
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: {
        Accept: "application/json",
        ...authHeader(),
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new ApiError(
      0,
      "NETWORK_ERROR",
      "Could not reach the Member 1 backend. Start it with uvicorn backend.app.main:app --port 8000.",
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
    throw new ApiError(
      response.status,
      "UNKNOWN_ERROR",
      `Request failed with HTTP ${response.status}.`,
      correlationHeader,
    );
  }
  return body as T;
}

function postJson<T>(path: string, payload: unknown): Promise<T> {
  return request<T>(path, { method: "POST", body: JSON.stringify(payload) });
}

export const api = {
  health: () => request<HealthResponse>("/health"),
  dependencies: () => request<DependenciesResponse>("/dependencies"),
  listAgents: () => request<AgentListResponse>("/agents"),
  enableAgent: (agentId: string) => postJson<AgentStateResponse>(`/agents/${encodeURIComponent(agentId)}/enable`, {}),
  disableAgent: (agentId: string) => postJson<AgentStateResponse>(`/agents/${encodeURIComponent(agentId)}/disable`, {}),
  runMode1: (payload: unknown) => postJson<ModeResult>("/modes/verify-lesson", payload),
  runMode2: (payload: unknown) => postJson<ModeResult>("/modes/solve-and-verify", payload),
  runMode3: (payload: unknown) => postJson<ModeResult>("/modes/runbook-verify", payload),
  runTask: (payload: unknown) => postJson<RunResponse>("/tasks/run", payload),
  getTaskRun: (runId: string) => request<RunResponse>(`/tasks/${encodeURIComponent(runId)}`),
  demoCatalog: () => request<PublicDemoCatalogResponse>("/demo/catalog"),
  runDemoExperiment: (payload: unknown) => postJson<PublicDemoExperimentResponse>("/demo/experiment", payload),
};
