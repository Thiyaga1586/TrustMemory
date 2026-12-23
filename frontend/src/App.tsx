import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import type { DependenciesResponse, HealthResponse } from "./api";
import { Badge, ModeBadge } from "./components/shared/Badge";
import { DependenciesPanel } from "./components/shared/DependenciesPanel";
import { ErrorBanner } from "./components/shared/ErrorBanner";
import { AgentsWorkspace } from "./features/agents/AgentsWorkspace";
import { ModeWorkbench } from "./features/modes/ModeWorkbench";

type TabKey = "agents" | "mode1" | "mode2" | "mode3" | "dependencies";

const TABS: Array<{ key: TabKey; label: string }> = [
  { key: "agents", label: "Agents" },
  { key: "mode1", label: "Mode 1 - Verify Lesson" },
  { key: "mode2", label: "Mode 2 - Solve & Verify" },
  { key: "mode3", label: "Mode 3 - Runbook Verify" },
  { key: "dependencies", label: "Dependencies" },
];

export default function App() {
  const [tab, setTab] = useState<TabKey>("agents");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [dependencies, setDependencies] = useState<DependenciesResponse | null>(null);
  const [error, setError] = useState<Error | null>(null);

  const loadDiagnostics = useCallback(async () => {
    setError(null);
    try {
      const [healthResponse, dependenciesResponse] = await Promise.all([api.health(), api.dependencies()]);
      setHealth(healthResponse);
      setDependencies(dependenciesResponse);
    } catch (err) {
      setError(err instanceof Error ? err : new Error("Backend diagnostics unavailable."));
    }
  }, []);

  useEffect(() => {
    void loadDiagnostics();
  }, [loadDiagnostics]);

  return (
    <div className="app-shell">
      <header className="app-header">
        <div className="brand">
          <div className="brand-mark">TM</div>
          <div>
            <div className="eyebrow">TrustMemory - Member 1</div>
            <h1>Agent Orchestration Console</h1>
          </div>
        </div>
        <div className="header-status">
          {health ? (
            <>
              <Badge tone="neutral">env: {health.app_env}</Badge>
              <ModeBadge mode={health.provider_mode} />
              <Badge tone={health.simulated_dependencies ? "fake" : "live"}>
                {health.simulated_dependencies ? "simulated dependencies" : "live dependencies"}
              </Badge>
              <span className="muted small mono">{health.service}</span>
            </>
          ) : (
            <span className="muted small">Checking backend...</span>
          )}
          <button type="button" className="btn btn-small" onClick={() => void loadDiagnostics()}>
            Refresh health
          </button>
        </div>
      </header>

      {error ? (
        <div className="content-wrap">
          <ErrorBanner error={error} title="Backend connection problem" />
          <div className="button-row">
            <button type="button" className="btn" onClick={() => void loadDiagnostics()}>
              Retry
            </button>
          </div>
        </div>
      ) : null}

      <nav className="tab-bar" aria-label="Workspaces">
        {TABS.map((item) => (
          <button
            key={item.key}
            type="button"
            className={`tab-button ${tab === item.key ? "tab-active" : ""}`}
            onClick={() => setTab(item.key)}
          >
            {item.label}
          </button>
        ))}
      </nav>

      <main className="content-wrap">
        {tab === "agents" ? <AgentsWorkspace onOpenMode={(mode) => setTab(mode)} /> : null}
        {tab === "mode1" ? <ModeWorkbench key="mode1" mode="mode1" /> : null}
        {tab === "mode2" ? <ModeWorkbench key="mode2" mode="mode2" /> : null}
        {tab === "mode3" ? <ModeWorkbench key="mode3" mode="mode3" /> : null}
        {tab === "dependencies" ? <DependenciesPanel dependencies={dependencies} /> : null}
      </main>

      <footer className="app-footer">
        <span>
          ModeResult envelopes distinguish candidate (CANDIDATE, unverified) from lifecycle statuses applied by collective
          memory authority. FAKE provider and FAKE Member 2/3 adapters are clearly labelled.
        </span>
      </footer>
    </div>
  );
}
