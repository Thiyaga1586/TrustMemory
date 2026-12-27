import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../../api";
import type { AgentProfile, DependenciesResponse, ModeResult } from "../../api";
import { Badge, ModeBadge, StatusBadge } from "../../components/shared/Badge";
import { ErrorBanner } from "../../components/shared/ErrorBanner";
import { ResultView } from "../../components/shared/ResultView";
import { SimulationNotice } from "../../components/shared/SimulationNotice";
import { apiKeyStore } from "../memory/api";
import { clonePayload, defaultMode2Request, defaultMode3Request } from "../modes/defaults";

function freshKey(prefix: string): string {
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

function runDefaultPayload(agent: AgentProfile): unknown {
  if (agent.role === "RUNBOOK_ADVERSARIAL_REVIEW") {
    const payload = clonePayload(defaultMode3Request) as Record<string, unknown>;
    payload.request_id = freshKey("req_ui_gamma");
    payload.idempotency_key = freshKey("idem_ui_gamma");
    return payload;
  }
  const payload = clonePayload(defaultMode2Request) as Record<string, unknown>;
  payload.request_id = freshKey("req_ui_agent");
  payload.idempotency_key = freshKey("idem_ui_agent");
  payload.agent_id = agent.agent_id;
  return payload;
}

export function AgentsWorkspace({ onOpenMode }: { onOpenMode?: (mode: "mode1" | "mode2" | "mode3") => void }) {
  const [agents, setAgents] = useState<AgentProfile[]>([]);
  const [deps, setDeps] = useState<DependenciesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [actionError, setActionError] = useState<ApiError | Error | null>(null);
  const [busyAgent, setBusyAgent] = useState<string | null>(null);
  const [runningAgent, setRunningAgent] = useState<string | null>(null);
  const [runResult, setRunResult] = useState<ModeResult | null>(null);
  const [runError, setRunError] = useState<ApiError | Error | null>(null);
  const [runAgentLabel, setRunAgentLabel] = useState<string>("");
  const hasApiKey = Boolean(apiKeyStore.get());

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [agentList, dependencyList] = await Promise.all([api.listAgents(), api.dependencies()]);
      setAgents(agentList.agents);
      setDeps(dependencyList);
    } catch (err) {
      setError(err instanceof Error ? err : new Error("Failed to load agents."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function toggleAgent(agent: AgentProfile) {
    setBusyAgent(agent.agent_id);
    setActionError(null);
    try {
      const next = agent.enabled ? await api.disableAgent(agent.agent_id) : await api.enableAgent(agent.agent_id);
      setAgents((current) => current.map((item) => (item.agent_id === next.agent_id ? next.agent : item)));
    } catch (err) {
      setActionError(err instanceof Error ? err : new Error("Failed to update agent state."));
    } finally {
      setBusyAgent(null);
    }
  }

  async function runDefault(agent: AgentProfile) {
    setRunningAgent(agent.agent_id);
    setRunError(null);
    setRunResult(null);
    setRunAgentLabel(`${agent.name} (${agent.agent_id})`);
    try {
      const payload = runDefaultPayload(agent);
      const result =
        agent.role === "RUNBOOK_ADVERSARIAL_REVIEW" ? await api.runMode3(payload) : await api.runMode2(payload);
      setRunResult(result);
    } catch (err) {
      setRunError(err instanceof Error ? err : new Error("Agent run failed."));
    } finally {
      setRunningAgent(null);
    }
  }

  const provider = deps?.dependencies.find((item) => item.dependency === "provider");

  return (
    <div className="agents-workspace">
      <div className="page-heading">
        <div>
          <div className="eyebrow">Agent registry & starter pack boundary</div>
          <h2>Specialist Agents</h2>
          <p className="muted">
            Three built-in specialist profiles. Permissions and enabled state are enforced by the backend registry; the
            UI only reflects server responses. Agents can never assign lifecycle status or verifier verdicts.
          </p>
        </div>
        <button type="button" className="btn" onClick={() => void load()} disabled={loading}>
          Refresh
        </button>
      </div>

      {deps ? (
        <div className="card provider-strip">
          <div className="badge-row">
            <span className="meta-label">Provider</span>
            <ModeBadge mode={provider?.mode} />
            <span className="mono small">{provider?.implementation ?? "unknown"}</span>
            <span className="muted small">
              env: {String(deps.settings.app_env)} | dependency mode: {String(deps.settings.dependency_mode)} |
              verification policy: {String(deps.settings.verification_policy_version)}
            </span>
          </div>
          <SimulationNotice simulated={deps.simulated} compact />
        </div>
      ) : null}

      <ErrorBanner error={error} title="Could not load the agent registry" />
      {error ? (
        <div className="button-row">
          <button type="button" className="btn" onClick={() => void load()}>
            Retry
          </button>
        </div>
      ) : null}
      <ErrorBanner error={actionError} title="Agent state update rejected" />

      {loading && agents.length === 0 ? <div className="empty-state">Loading agents...</div> : null}

      <div className="agent-grid">
        {agents.map((agent) => {
          const isGamma = agent.role === "RUNBOOK_ADVERSARIAL_REVIEW";
          return (
            <article key={agent.agent_id} className={`card agent-card ${agent.enabled ? "" : "agent-disabled"}`}>
              <div className="agent-card-head">
                <div>
                  <div className="eyebrow mono">{agent.agent_id}</div>
                  <h3>{agent.name}</h3>
                  <Badge tone={isGamma ? "warning" : "info"}>{agent.role}</Badge>
                </div>
                <div className="badge-row right">
                  <StatusBadge value={agent.enabled ? "ENABLED" : "DISABLED"} />
                  <Badge tone={agent.enabled ? "success" : "danger"}>{agent.enabled ? "enabled" : "disabled"}</Badge>
                </div>
              </div>
              <p className="small">{agent.description}</p>
              <div className="kv">
                <span>Permitted actions</span>
                <span className="chip-row">
                  {agent.permitted_action_ids.length === 0 ? (
                    <Badge tone="warning">none - review only</Badge>
                  ) : (
                    agent.permitted_action_ids.map((action) => (
                      <Badge key={action} tone="neutral">
                        {action}
                      </Badge>
                    ))
                  )}
                </span>
              </div>
              <div className="kv">
                <span>Max tool steps</span>
                <span className="mono">{agent.maximum_tool_steps}</span>
              </div>
              <div className="kv">
                <span>Timeout</span>
                <span className="mono">{agent.timeout_seconds}s</span>
              </div>
              <div className="kv">
                <span>Prompt / profile</span>
                <span className="mono small">
                  {agent.prompt_version} / v{agent.profile_version}
                </span>
              </div>
              <div className="kv">
                <span>Starter pack</span>
                <span className="small">
                  {agent.memory_policy.use_starter_pack
                    ? `enabled, top_k=${agent.memory_policy.retrieval_top_k}, conditional=${String(agent.memory_policy.include_conditional)}`
                    : "disabled"}
                </span>
              </div>

              <div className="button-row spaced-top">
                <button
                  type="button"
                  className={`btn ${agent.enabled ? "btn-danger-outline" : "btn-primary"}`}
                  disabled={!hasApiKey || busyAgent === agent.agent_id}
                  title={hasApiKey ? undefined : "Enter an API key in Connection settings to toggle agent availability."}
                  onClick={() => void toggleAgent(agent)}
                >
                  {busyAgent === agent.agent_id ? "Updating..." : agent.enabled ? "Disable" : "Enable"}
                </button>
                <button
                  type="button"
                  className="btn"
                  disabled={!hasApiKey || runningAgent === agent.agent_id}
                  title={hasApiKey ? undefined : "Enter an API key in Connection settings to run direct authenticated tasks."}
                  onClick={() => void runDefault(agent)}
                >
                  {runningAgent === agent.agent_id
                    ? "Running..."
                    : isGamma
                      ? "Run default Gamma runbook review"
                      : "Run default task (Mode 2)"}
                </button>
                {onOpenMode ? (
                  <button
                    type="button"
                    className="btn btn-link"
                    onClick={() => onOpenMode(isGamma ? "mode3" : "mode2")}
                  >
                    Open {isGamma ? "Mode 3" : "Mode 2"} form
                  </button>
                ) : null}
              </div>
            </article>
          );
        })}
      </div>

      <ErrorBanner error={runError} title={`Default run for ${runAgentLabel} failed`} />
      {runResult ? (
        <div className="result-anchor">
          <div className="section-title-row">
            <h3>Latest timeline - {runAgentLabel}</h3>
            <button type="button" className="btn btn-link" onClick={() => setRunResult(null)}>
              Clear
            </button>
          </div>
          <ResultView result={runResult} />
        </div>
      ) : null}
    </div>
  );
}
