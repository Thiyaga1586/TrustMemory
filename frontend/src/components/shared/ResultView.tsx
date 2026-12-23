import type { ModeResult, TraceEvent } from "../../api";
import { Badge, ModeBadge, StatusBadge } from "./Badge";
import { JsonBlock } from "./JsonBlock";
import { SimulationNotice } from "./SimulationNotice";
import { Timeline, formatTime } from "./Timeline";

function traceLabel(event: TraceEvent): string {
  const raw = event.event_type ?? event.eventType ?? event.type ?? "EVENT";
  return String(raw).replace(/_/g, " ");
}

function traceDetail(event: TraceEvent): string | undefined {
  const parts: string[] = [];
  if (event.stage) parts.push(`stage: ${String(event.stage)}`);
  if (event.sequence_number !== undefined) parts.push(`#${String(event.sequence_number)}`);
  if (event.timestamp) parts.push(formatTime(String(event.timestamp)));
  return parts.length ? parts.join(" | ") : undefined;
}

function claimVerdictTone(verdict: string | null): string {
  switch (verdict) {
    case "SUPPORTED":
      return "success";
    case "CONTRADICTED":
      return "danger";
    case "INSUFFICIENT_EVIDENCE":
      return "warning";
    default:
      return "neutral";
  }
}

export function ResultView({ result }: { result: ModeResult }) {
  const candidate = result.candidate;
  const lifecycle = result.lifecycle_status ?? candidate?.lifecycle_status ?? null;
  const traceEvents = result.trace_events.length > 0 ? result.trace_events : result.agent_run?.trace_events ?? [];

  return (
    <section className="result-panel" aria-label="Mode result">
      <div className="result-header">
        <div>
          <div className="eyebrow">ModeResult</div>
          <h3>{result.mode.replace(/_/g, " ")}</h3>
        </div>
        <div className="badge-row">
          <StatusBadge value={result.status} label="Mode" />
          <StatusBadge value={lifecycle} label="Lifecycle" />
          <Badge tone={result.verification_applied ? "success" : "neutral"}>
            verification_applied: {String(result.verification_applied)}
          </Badge>
          <Badge tone={result.simulated ? "fake" : "live"}>{result.simulated ? "SIMULATED" : "NOT SIMULATED"}</Badge>
        </div>
      </div>

      <div className="meta-grid">
        <div>
          <span className="meta-label">Mode status</span>
          <StatusBadge value={result.status} />
        </div>
        <div>
          <span className="meta-label">Selected lifecycle status</span>
          <StatusBadge value={lifecycle} />
        </div>
        <div>
          <span className="meta-label">Verification requested / applied</span>
          <span>
            {String(result.verification_requested)} / {String(result.verification_applied)}
          </span>
        </div>
        <div>
          <span className="meta-label">Agent</span>
          <span className="mono">{result.agent_id}</span>
        </div>
        <div>
          <span className="meta-label">Task</span>
          <span className="mono">{result.task_id}</span>
        </div>
        <div>
          <span className="meta-label">Correlation ID</span>
          <span className="mono small">{result.correlation_id}</span>
        </div>
      </div>

      <SimulationNotice simulated={result.simulated} notes={result.simulation_notes} />

      {result.failure ? (
        <div className="banner banner-danger" role="alert">
          <div className="banner-title">
            Failure <span className="mono">[{result.failure.code}]</span> at {result.failure.stage}
          </div>
          <div>{result.failure.message}</div>
          <div className="muted small">
            retryable: {String(result.failure.retryable)} | occurred {formatTime(result.created_at)}
          </div>
        </div>
      ) : null}

      <div className="grid-two">
        <div className="card">
          <h4>Candidate lesson & lifecycle authority</h4>
          {!candidate ? (
            <p className="muted">No candidate lesson was published or resolved for this result.</p>
          ) : (
            <>
              <div className="kv">
                <span>Lesson</span>
                <span className="mono">
                  {candidate.lesson_id} v{candidate.version}
                </span>
              </div>
              <div className="kv">
                <span>Stored lifecycle status</span>
                <StatusBadge value={candidate.lifecycle_status} />
              </div>
              <div className="kv">
                <span>Authority</span>
                <Badge tone={candidate.authority === "MEMBER_2_MEMORY_SERVICE" ? "info" : "warning"}>
                  {candidate.authority}
                </Badge>
              </div>
              <div className="kv">
                <span>Verification reference</span>
                <span className="mono small">{candidate.verification_id ?? "none"}</span>
              </div>
              {candidate.lifecycle_status === "CANDIDATE" ? (
                <div className="banner banner-warning banner-compact">
                  <strong>CANDIDATE only:</strong> this draft has not been verified. It has no verifier-assigned
                  lifecycle status and must not be treated or displayed as a verified lesson.
                </div>
              ) : (
                <div className="banner banner-info banner-compact">
                  Lifecycle status <strong>{candidate.lifecycle_status}</strong> was returned and applied by collective
                  memory authority (<span className="mono">MEMBER_2_MEMORY_SERVICE</span>). Agent-reported outcomes and
                  Gamma reviews are advisory and never assign lifecycle.
                </div>
              )}
              {!result.verification_applied ? (
                <div className="banner banner-warning banner-compact">
                  <strong>Verification was not applied.</strong> The candidate remains at its stored status above.
                </div>
              ) : null}
            </>
          )}
          {result.input_format ? (
            <div className="kv">
              <span>Input format</span>
              <Badge tone="neutral">{result.input_format}</Badge>
            </div>
          ) : null}
          {result.input_excerpt ? <p className="excerpt">{result.input_excerpt}</p> : null}
        </div>

        <div className="card">
          <h4>Verification report</h4>
          {!result.verification_report ? (
            <p className="muted">No verification report was received for this result.</p>
          ) : (
            <>
              <div className="kv">
                <span>Report</span>
                <span className="mono small">{result.verification_report.verification_id}</span>
              </div>
              <div className="kv">
                <span>Bound lesson</span>
                <span className="mono small">
                  {result.verification_report.lesson_id} v{result.verification_report.lesson_version}
                </span>
              </div>
              <div className="kv">
                <span>Verifier mode</span>
                <ModeBadge mode={result.verification_report.verifier_mode} />
              </div>
              <div className="kv">
                <span>Recommendation (advisory)</span>
                <StatusBadge value={result.verification_report.recommendation.recommended_status} />
              </div>
              <p className="small">{result.verification_report.recommendation.rationale}</p>
              <div className="kv">
                <span>Policy version</span>
                <span className="mono small">{result.verification_report.policy_version}</span>
              </div>
            </>
          )}
          {result.gamma_review ? (
            <>
              <h4 className="spaced-top">Gamma advisory runbook review</h4>
              <p className="small">{result.gamma_review.summary}</p>
              {result.gamma_review.dangerous_generalizations.length > 0 ? (
                <div className="banner banner-warning banner-compact">
                  <strong>Dangerous generalizations:</strong>
                  <ul className="tight-list">
                    {result.gamma_review.dangerous_generalizations.map((item) => (
                      <li key={item}>{item}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {result.gamma_review.missing_preconditions.length > 0 ? (
                <div className="small">
                  <strong>Missing preconditions:</strong> {result.gamma_review.missing_preconditions.join("; ")}
                </div>
              ) : null}
              {result.gamma_review.further_checks.length > 0 ? (
                <div className="small">
                  <strong>Further checks:</strong> {result.gamma_review.further_checks.join("; ")}
                </div>
              ) : null}
            </>
          ) : null}
        </div>
      </div>

      {result.claims.length > 0 ? (
        <div className="card">
          <h4>Atomic claim outcomes</h4>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Claim</th>
                  <th>Type</th>
                  <th>Criticality</th>
                  <th>Statement</th>
                  <th>Verdict</th>
                  <th>Rationale</th>
                </tr>
              </thead>
              <tbody>
                {result.claims.map((claim) => (
                  <tr key={claim.claim_id}>
                    <td className="mono small">{claim.claim_id}</td>
                    <td>{claim.claim_type}</td>
                    <td>{claim.criticality}</td>
                    <td>{claim.statement}</td>
                    <td>
                      {claim.verdict ? (
                        <Badge tone={claimVerdictTone(claim.verdict) as "success" | "danger" | "warning" | "neutral"}>
                          {claim.verdict}
                        </Badge>
                      ) : (
                        <Badge tone="neutral">NOT VERIFIED</Badge>
                      )}
                    </td>
                    <td className="small">{claim.rationale ?? "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {result.runbook_comparisons.length > 0 ? (
        <div className="card">
          <h4>Runbook claim comparisons (evidence only, never executable instructions)</h4>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Claim</th>
                  <th>Comparison</th>
                  <th>Runbook claim</th>
                  <th>Rationale</th>
                  <th>Section</th>
                </tr>
              </thead>
              <tbody>
                {result.runbook_comparisons.map((item, index) => (
                  <tr key={`${item.claim_id ?? "none"}-${index}`}>
                    <td className="mono small">{item.claim_id ?? "-"}</td>
                    <td>
                      <Badge tone={claimVerdictTone(item.comparison) as "success" | "danger" | "warning" | "neutral"}>
                        {item.comparison}
                      </Badge>
                    </td>
                    <td className="small">{item.runbook_claim}</td>
                    <td className="small">{item.rationale}</td>
                    <td className="small">{item.reference_section}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {result.agent_run ? (
        <div className="card">
          <div className="section-header">
            <h4>Agent run</h4>
            <StatusBadge value={result.agent_run.status} />
          </div>
          <div className="meta-grid">
            <div>
              <span className="meta-label">Run</span>
              <span className="mono small">{result.agent_run.run_id}</span>
            </div>
            <div>
              <span className="meta-label">Agent-reported outcome (not verification)</span>
              <StatusBadge value={result.agent_run.agent_reported_outcome} />
            </div>
            <div>
              <span className="meta-label">Model calls / repairs</span>
              <span>
                {result.agent_run.model_metadata.total_model_calls} / {result.agent_run.model_metadata.repair_attempts}
              </span>
            </div>
            <div>
              <span className="meta-label">Provider mode</span>
              <div className="badge-row">
                <ModeBadge mode={result.agent_run.model_metadata.provider_mode} />
                <span className="mono small">{result.agent_run.model_metadata.adapter}</span>
              </div>
            </div>
            <div>
              <span className="meta-label">Memory usage</span>
              {result.agent_run.memory_used ? (
                <div className="badge-row">
                  <Badge tone={result.agent_run.memory_used.status === "APPLIED" ? "success" : "neutral"}>
                    {result.agent_run.memory_used.status}
                  </Badge>
                  {result.agent_run.memory_used.applied_lesson_id ? (
                    <span className="mono small">
                      {result.agent_run.memory_used.applied_lesson_id} v
                      {result.agent_run.memory_used.applied_lesson_version}
                    </span>
                  ) : null}
                </div>
              ) : (
                <span className="muted">none</span>
              )}
            </div>
            <div>
              <span className="meta-label">Tool execution</span>
              <span>{result.agent_run.tool_results.length} result(s), simulated: {String(result.agent_run.tool_results.every((item) => item.simulated))}</span>
            </div>
          </div>
          {result.agent_run.execution_summary ? <p className="small">{result.agent_run.execution_summary}</p> : null}
          {result.agent_run.tool_results.length > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Action</th>
                    <th>Status</th>
                    <th>Simulated</th>
                    <th>Summary</th>
                    <th>Error code</th>
                  </tr>
                </thead>
                <tbody>
                  {result.agent_run.tool_results.map((item, index) => (
                    <tr key={index}>
                      <td className="mono small">{item.action_id}</td>
                      <td>
                        <StatusBadge value={item.status} />
                      </td>
                      <td>
                        <Badge tone={item.simulated ? "fake" : "live"}>{item.simulated ? "FAKE" : "LIVE"}</Badge>
                      </td>
                      <td className="small">{item.summary}</td>
                      <td className="mono small">{item.error_code ?? "-"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="muted small">No tool actions were executed by this agent run.</p>
          )}
        </div>
      ) : null}

      <div className="grid-two">
        <div className="card">
          <h4>Orchestration state history</h4>
          <Timeline
            steps={result.state_history.map((item) => ({
              label: item.to_state,
              detail: `${item.from_state} -> ${item.to_state}`,
              reason: item.reason ?? undefined,
              at: item.at,
            }))}
            emptyLabel="No state transitions recorded."
          />
        </div>
        <div className="card">
          <h4>Trace events ({traceEvents.length})</h4>
          <Timeline
            steps={traceEvents.slice(0, 60).map((event) => ({
              label: traceLabel(event),
              detail: traceDetail(event),
              tone: "info",
              data: event.payload,
            }))}
            emptyLabel="No trace events recorded."
          />
          {traceEvents.length > 60 ? <p className="muted small">Showing first 60 of {traceEvents.length} events.</p> : null}
        </div>
      </div>

      {result.limitations.length > 0 ? (
        <div className="card">
          <h4>Limitations & simulation labels</h4>
          <ul className="tight-list">
            {result.limitations.map((item, index) => (
              <li key={`${index}-${item}`}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {result.experience ? (
        <div className="card">
          <h4>Private experience extracted</h4>
          <div className="kv">
            <span>Experience</span>
            <span className="mono small">{result.experience.experience_id}</span>
          </div>
          <div className="kv">
            <span>Visibility</span>
            <Badge tone="info">{result.experience.visibility}</Badge>
          </div>
          <p className="small">{result.experience.summary}</p>
        </div>
      ) : null}

      <JsonBlock value={result} summary="Raw ModeResult JSON" />
    </section>
  );
}
