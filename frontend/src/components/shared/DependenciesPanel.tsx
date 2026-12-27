import type { DependenciesResponse } from "../../api";
import { Badge, ModeBadge } from "./Badge";
import { JsonBlock } from "./JsonBlock";
import { SimulationNotice } from "./SimulationNotice";

export function DependenciesPanel({ dependencies }: { dependencies: DependenciesResponse | null }) {
  if (!dependencies) {
    return <div className="empty-state">Loading dependency diagnostics...</div>;
  }
  return (
    <div className="dependencies-panel">
      <div className="page-heading">
        <div>
          <div className="eyebrow">GET /api/v1/dependencies</div>
          <h2>Dependency Boundaries</h2>
          <p className="muted">
            Every wired port reports its honest mode. FAKE adapters are deterministic test doubles and are never presented
            as the real Member 2 memory service or Member 3 verifier/sandbox. Secrets and provider URLs are never returned.
          </p>
        </div>
      </div>

      <SimulationNotice simulated={dependencies.simulated} compact />

      <div className="dep-grid">
        {dependencies.dependencies.map((dep) => (
          <article key={dep.dependency} className="card dep-card">
            <div className="section-header">
              <h3>{dep.dependency}</h3>
              <ModeBadge mode={dep.mode} />
            </div>
            <div className="kv">
              <span>Implementation</span>
              <span className="mono">{dep.implementation}</span>
            </div>
            <div className="kv">
              <span>Simulated</span>
              <Badge tone={dep.is_simulated ? "fake" : "live"}>{dep.is_simulated ? "FAKE" : "LIVE"}</Badge>
            </div>
            <p className="small">{dep.notes}</p>
          </article>
        ))}
      </div>

      <div className="card">
        <h4>Non-secret settings diagnostics</h4>
        <div className="kv-grid">
          {Object.entries(dependencies.settings).map(([key, value]) => (
            <div key={key} className="kv">
              <span className="mono small">{key}</span>
              <span className="mono small">{String(value)}</span>
            </div>
          ))}
        </div>
        <p className="muted small">
          API keys and base URLs are intentionally absent. Only boolean "configured" flags are exposed.
        </p>
      </div>

      <div className="card">
        <h4>Team extension points (not implemented in Member 1 branch)</h4>
        <div className="kv-grid">
          <div className="kv">
            <span>Collective Memory Explorer</span>
            <Badge tone="neutral">Member 2 extension point</Badge>
          </div>
          <div className="kv">
            <span>Conflict Review</span>
            <Badge tone="neutral">Member 2 extension point</Badge>
          </div>
          <div className="kv">
            <span>Verification Lab</span>
            <Badge tone="neutral">Member 3 extension point</Badge>
          </div>
          <div className="kv">
            <span>Evaluation Center</span>
            <Badge tone="neutral">Member 3 extension point</Badge>
          </div>
        </div>
      </div>

      <JsonBlock value={dependencies} summary="Raw dependencies JSON" />
    </div>
  );
}
