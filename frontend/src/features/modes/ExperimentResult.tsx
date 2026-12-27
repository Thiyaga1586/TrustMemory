import {ModelExecution} from '../transfer/ModelExecution';
import {TransferAudit,LessonBoundary,type TransferTrace} from '../transfer/TransferAudit';
import { useEffect, useState } from 'react';
import type { ModeResult } from '../../api';
import { request } from '../../api/client';
import { JsonBlock } from '../../components/shared/JsonBlock';
import { ResultView } from '../../components/shared/ResultView';
import { StatusBadge } from '../../components/shared/Badge';
import type { Fixture } from './liveExamples';

export type Evidence = { record: Record<string, unknown>; payload: Record<string, unknown> };
export const recordOf = (x: unknown): Record<string, unknown> => x && typeof x === 'object' && !Array.isArray(x) ? x as Record<string, unknown> : {};
export const readable = (x: string) => x.replaceAll('_', ' ').toLowerCase();
const measurement = (x: unknown) => typeof x === 'number' && Number.isFinite(x) && x >= 0 ? x : null;
const format = (x: number | null, unit = '') => x === null ? 'Unavailable' : `${Number(x.toFixed(3))}${unit}`;
const booleanLabel = (x: unknown, yes: string, no: string) => x === true || x === 1 ? yes : x === false || x === 0 ? no : 'Unavailable';
const countSamples = (x: unknown) => Array.isArray(x) ? x.length : null;

export function appliedToMemory(result: ModeResult) {
  return result.verification_applied === true && result.candidate?.lifecycle_status === 'VERIFIED' && result.lifecycle_status === 'VERIFIED';
}

function useEvidence(result: ModeResult, bundledEvidence?: Evidence[]) {
  const id = result.verification_report?.verification_id;
  const [data, setData] = useState<Evidence[]>(bundledEvidence ?? []);
  const [loading, setLoading] = useState(bundledEvidence === undefined && Boolean(id));
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (bundledEvidence !== undefined) {
      setData(bundledEvidence);
      setLoading(false);
      setError('');
      return;
    }
    let current = true;
    setData([]); setError(''); setLoading(Boolean(id));
    if (id) request<Evidence[]>(`/verification/${encodeURIComponent(id)}/evidence`).then(items => {
      if (current) setData(items);
    }).catch((err: unknown) => { if (current) setError(err instanceof Error ? err.message : String(err)); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [id, retry, bundledEvidence]);
  const experiments = data.filter(x => Object.keys(recordOf(x.payload.metrics)).length > 0);
  const unique = experiments.filter((x, i) => experiments.findIndex(y => JSON.stringify(y.payload) === JSON.stringify(x.payload)) === i);
  return { data, experiments: unique, loading, error, retry: () => setRetry(x => x + 1) };
}

function TimingChart({ payload }: { payload: Record<string, unknown> }) {
  const metrics = recordOf(payload.metrics);
  const baseline = recordOf(payload.baseline);
  const candidate = recordOf(payload.candidate);
  const values = [measurement(metrics.baseline_ms), measurement(metrics.candidate_ms)];
  const sampleCounts = [countSamples(baseline.samples_ms), countSamples(candidate.samples_ms)];
  const maximum = Math.max(values[0] ?? 0, values[1] ?? 0);
  const magnitude = maximum > 0 ? 10 ** Math.floor(Math.log10(maximum)) : 1;
  const scale = maximum > 0 ? Math.ceil(maximum / magnitude) * magnitude : 1;
  const labels = ['Baseline', 'Candidate'];
  return <div className="ux-timing" aria-label="Measured query timings, median milliseconds">
    <h3>Query time <span>· median (ms)</span></h3>
    {values.every(v => v === null) ? <p className="ux-muted">Query timing was unavailable for this run.</p> : <>
      {labels.map((label, i) => <div className="ux-chart-row" key={label}>
        <div className="ux-chart-label"><b>{label}</b><small>{sampleCounts[i] === null ? 'Samples unavailable' : `${sampleCounts[i]} samples`}</small></div>
        <div className="ux-bar-track" aria-hidden="true"><div className={i === 0 ? 'ux-bar ux-base' : 'ux-bar ux-candidate'} style={{ width: `${(values[i] ?? 0) / scale * 100}%` }} /></div>
        <strong className="ux-chart-value">{format(values[i], ' ms')}</strong>
      </div>)}
      <div className="ux-chart-axis" aria-hidden="true"><span>0</span>{[.25, .5, .75, 1].map(v => <span key={v}>{Number((scale * v).toPrecision(3))}</span>)}</div>
      <p className="ux-axis-title">Query time (ms)</p>
    </>}
  </div>;
}

function RetryChart({ payload }: { payload: Record<string, unknown> }) {
  const metrics = recordOf(payload.metrics);
  const action = recordOf(payload.action);
  const attempts = Array.isArray(payload.candidate_attempts) ? payload.candidate_attempts.map(recordOf) : [];
  const baseline = Array.isArray(payload.baseline_attempts) ? payload.baseline_attempts.map(recordOf) : [];
  return <div className="ux-timing">
    <h3>Retry sequence</h3>
    <div className="ux-retry-rail" aria-label="Candidate retry attempts">{attempts.length ? attempts.map((attempt, i) => <div className="ux-attempt" key={i}>
      <span className={attempt.outcome === 'success' ? 'ux-attempt-ok' : 'ux-attempt-wait'}>{i + 1}</span>
      <b>{typeof attempt.outcome === 'string' ? readable(attempt.outcome) : 'Unknown'}</b>
      {measurement(attempt.delay_ms) !== null && <small>Wait {format(measurement(attempt.delay_ms), ' ms')}</small>}
    </div>) : <p>No attempts recorded.</p>}</div>
    <dl className="ux-metric-pairs"><div><dt>Candidate operation</dt><dd>{booleanLabel(metrics.action_success, 'Succeeded', 'Failed / exhausted')}</dd></div><div><dt>Baseline operation</dt><dd>{booleanLabel(metrics.baseline_operation_success, 'Succeeded', 'Failed')}</dd></div><div><dt>Baseline attempts</dt><dd>{baseline.length || (payload.baseline_attempts ? 0 : 'Unavailable')}</dd></div><div><dt>Configured deadline</dt><dd>{format(measurement(action.deadline_ms), ' ms')}</dd></div><div><dt>Elapsed retry time</dt><dd>{format(measurement(metrics.retry_elapsed_ms), ' ms')}</dd></div></dl>
  </div>;
}

function CacheChart({ payload }: { payload: Record<string, unknown> }) {
  const metrics = recordOf(payload.metrics);
  const action = recordOf(payload.action);
  const values = [measurement(metrics.cache_hits), measurement(metrics.cache_misses)];
  const max = Math.max(values[0] ?? 0, values[1] ?? 0, 1);
  return <div className="ux-timing"><h3>Cache usage</h3>{['Hits', 'Misses'].map((label, i) => <div className="ux-chart-row" key={label}><b>{label}</b><div className="ux-bar-track" aria-hidden="true"><div className={`ux-bar ${i ? 'ux-base' : 'ux-candidate'}`} style={{ width: `${(values[i] ?? 0) / max * 100}%` }}/></div><strong>{format(values[i])}</strong></div>)}
    <dl className="ux-metric-pairs"><div><dt>Time to live</dt><dd>{format(measurement(action.ttl_seconds), ' s')}</dd></div><div><dt>Expiry tested</dt><dd>{booleanLabel(metrics.ttl_expired, 'Passed', 'Failed')}</dd></div><div><dt>Write invalidation</dt><dd>{booleanLabel(metrics.cache_invalidated, 'Passed', 'Failed')}</dd></div><div><dt>Result correctness</dt><dd>{booleanLabel(metrics.correct, 'Preserved', 'Changed')}</dd></div></dl>
  </div>;
}

function ActionChart({ payload }: { payload: Record<string, unknown> }) {
  const action = recordOf(payload.action).action_id;
  return action === 'retry_with_backoff' ? <RetryChart payload={payload}/> : action === 'cache_read_query' ? <CacheChart payload={payload}/> : <TimingChart payload={payload}/>;
}

function ExperimentDetail({ evidence }: { evidence: Evidence }) {
  const payload = evidence.payload;
  const fixture = recordOf(payload.fixture);
  const metrics = recordOf(payload.metrics);
  const action = recordOf(payload.action);
  const baseline = recordOf(payload.baseline), candidate = recordOf(payload.candidate);
  return <article className="ux-experiment-detail">
    <h3>{String(fixture.fixture_id ?? 'Recorded fixture')}</h3><p className="ux-muted">{typeof fixture.workload === 'string' ? readable(fixture.workload) : 'Workload unavailable'} · {typeof action.action_id === 'string' ? readable(action.action_id) : 'Action unavailable'}</p>
    <ActionChart payload={payload}/>
    <dl className="ux-metric-pairs"><div><dt>Result correctness</dt><dd>{booleanLabel(metrics.correct, 'Preserved', 'Changed')}</dd></div><div><dt>Performance improvement</dt><dd>{booleanLabel(metrics.improved, 'Supported in fixture', 'Not supported in fixture')}</dd></div><div><dt>Query plan changed</dt><dd>{booleanLabel(metrics.plan_changed, 'Yes', 'No')}</dd></div>{metrics.write_overhead_ratio !== undefined && <div><dt>Candidate / baseline write time</dt><dd>{format(measurement(metrics.write_overhead_ratio), '×')}</dd></div>}{action.action_id === 'analyze_table' && <div><dt>Statistics updated</dt><dd>{booleanLabel(metrics.stats_changed, 'Yes', 'No')}</dd></div>}</dl>
    {Array.isArray(baseline.plan) && Array.isArray(candidate.plan) && <div className="ux-plans"><div><h4>Baseline query plan</h4><pre>{baseline.plan.join('\n')}</pre></div><div><h4>Candidate query plan</h4><pre>{candidate.plan.join('\n')}</pre></div></div>}
    {action.action_id === 'analyze_table' && <div className="ux-plans"><JsonBlock value={payload.stats_before} summary="Statistics before"/><JsonBlock value={payload.stats_after} summary="Statistics after"/></div>}
    {action.action_id === 'cache_read_query' && <dl className="ux-metric-pairs">{['insert_invalidated','update_invalidated','delete_invalidated'].map(k => <div key={k}><dt>{readable(k)}</dt><dd>{booleanLabel(metrics[k], 'Passed', 'Failed')}</dd></div>)}</dl>}
    <JsonBlock value={payload} summary="All measurements, sample values and fixture metadata"/>
  </article>;
}

function TransferDiagram({ admitted }: { admitted: boolean }) {
  return <svg className="ux-transfer" viewBox="0 0 340 72" role="img" aria-label={admitted ? 'Verification applied and lesson available in memory' : 'Lesson was not admitted to verified memory'}><g stroke="#b4b7a5" strokeWidth="1.5" fill="none"><path d="M58 25H98M145 25H187M247 25H286"/></g><circle cx="35" cy="25" r="22" fill="none" stroke="var(--ux-green)" strokeWidth="1.5"/><path d="M121 2L145 25 121 48 98 25Z" stroke="var(--ux-green)" fill="none" strokeWidth="1.5"/><g fill="none" stroke={admitted ? 'var(--ux-green)' : '#969884'} strokeWidth="3.5"><rect x="191" y="13" width="35" height="18" rx="9" transform="rotate(-25 208 22)"/><rect x="209" y="20" width="35" height="18" rx="9" transform="rotate(-25 226 29)"/></g><circle cx="308" cy="25" r="22" fill="none" stroke="#969884" strokeWidth="1.5"/><g fill="var(--ux-ink)" textAnchor="middle" fontSize="12" fontWeight="600"><text x="35" y="61">Alpha</text><text x="121" y="61">Verify</text><text x="217" y="61">Memory</text><text x="308" y="61">Beta</text></g></svg>;
}

const tabs = ['Summary', 'Evidence', 'Transfer', 'Run history', 'Raw data'] as const;
type Tab = typeof tabs[number];
export function ExperimentResult({
  result,
  fixture,
  onEdit,
  onBeta,
  onShare,
  bundledEvidence,
  bundledDecisions,
  bundledContract,
  bundledLineage,
  betaSummary,
  viewingBeta = false,
  onBackToAlpha,
}: {
  result: ModeResult;
  fixture?: Fixture;
  onEdit: () => void;
  onBeta: () => void;
  onShare: () => void;
  bundledEvidence?: Evidence[];
  bundledDecisions?: TransferTrace[];
  bundledContract?: Record<string, unknown> | null;
  bundledLineage?: Record<string, unknown> | null;
  betaSummary?: ModeResult | null;
  viewingBeta?: boolean;
  onBackToAlpha?: () => void;
}) {
  const [tab, setTab] = useState<Tab>('Summary');
  const { data, experiments, loading, error, retry } = useEvidence(result, bundledEvidence);
  const admitted = appliedToMemory(result);
  const recommendation = result.verification_report?.recommendation.recommended_status;
  const lifecycle = result.lifecycle_status ?? result.candidate?.lifecycle_status;
  const blocked = recommendation === 'QUARANTINED' || lifecycle === 'QUARANTINED' || result.claims.some(c => c.criticality === 'CRITICAL' && c.verdict === 'CONTRADICTED');
  const headline = result.failure ? 'The experiment could not finish.' : viewingBeta ? (result.applied_lesson ? 'Beta applied Alpha’s verified lesson.' : 'Beta completed without applying a lesson.') : admitted ? 'The fix holds up.' : blocked ? 'This claim did not hold up.' : 'We need more evidence.';
  const rationale = result.failure?.message ?? result.verification_report?.recommendation.rationale ?? result.agent_run?.execution_summary ?? 'No independent verification report was returned.';
  const first = experiments.find(x => recordOf(x.payload.fixture).fixture_id === fixture?.fixture_id) ?? experiments[0];
  const scope = recordOf(result.candidate?.draft.scope);
  const action = recordOf(result.candidate?.draft.action);
  const actualFixtureId = typeof action.fixture_id === 'string' ? action.fixture_id : fixture?.fixture_id;
  const selectedScope = [scope.database_engine ?? 'SQLite', scope.workload_profile ?? fixture?.workload, actualFixtureId].filter(Boolean).map(x => typeof x === 'string' && x.includes('_') ? readable(x) : String(x)).join(' · ');
  const knowledgeUrl = result.candidate ? `/knowledge.html#lesson=${encodeURIComponent(result.candidate.lesson_id)}&v=${result.candidate.version}` : '/knowledge.html';
  const prov = recordOf(result.extracted_lesson?.provenance);
  const modelMeta = result.agent_run?.model_metadata;
  const modelLabel = modelMeta ? `${modelMeta.provider} · ${modelMeta.model_id} (${modelMeta.provider_mode})` : prov.model_id && prov.model_id !== 'manual' ? `${String(prov.provider ?? 'provider')} · ${String(prov.model_id)}` : null;
  const isPublicDemo = bundledEvidence !== undefined;
  return <section className="ux-result" data-tour="result" aria-label="Experiment result">
    <div className="ux-verdict-row"><div><p className="ux-overline">{viewingBeta ? 'Agent Beta · cold-start transfer' : 'Recorded outcome'}</p><h2 tabIndex={-1}>{headline}</h2><p>{rationale}</p><div className={`ux-status ${viewingBeta ? (result.applied_lesson ? 'ux-success' : 'ux-warning') : admitted ? 'ux-success' : blocked ? 'ux-danger' : 'ux-warning'}`}><span aria-hidden="true">{viewingBeta ? (result.applied_lesson ? '✓' : '!') : admitted ? '✓' : blocked ? '×' : '!'}</span>{viewingBeta ? (result.applied_lesson ? `Applied ${result.applied_lesson.lesson_id} (${result.memory_usage?.status ?? 'APPLIED'})` : `Memory: ${result.memory_usage?.status ?? 'NOT_APPLIED'}`) : admitted ? 'Verified for this scope' : lifecycle ? `Memory: ${readable(lifecycle)}` : 'No memory promotion recorded'}</div>{modelLabel && <p className="ux-muted small">Model: {modelLabel} · SQLite verification: {result.verification_report?.is_simulated === false ? 'REAL' : result.verification_report ? 'SIMULATED' : 'N/A'}</p>}</div><TransferDiagram admitted={admitted || Boolean(viewingBeta && result.applied_lesson)}/></div>
    <ModelExecution run={result.agent_run}/>
    {viewingBeta && result.applied_lesson && <div className="ux-context"><strong>Transferred lesson:</strong> <span>{result.applied_lesson.title} ({result.applied_lesson.lesson_id} v{result.applied_lesson.version})</span>{result.outcome_feedback && <span> · Outcome feedback: {result.outcome_feedback.outcome}</span>}</div>}
    {!viewingBeta && betaSummary && <div className="ux-context"><strong>Beta transfer completed in the same isolated workspace:</strong> <span>{betaSummary.applied_lesson ? `Applied ${betaSummary.applied_lesson.lesson_id} (${betaSummary.memory_usage?.status ?? 'APPLIED'})` : `Memory status: ${betaSummary.memory_usage?.status ?? 'NOT_APPLIED'}`}</span></div>}
    <div className="ux-action-row" data-tour="share">{viewingBeta && onBackToAlpha && <button type="button" className="ux-primary" onClick={onBackToAlpha}>← Back to Alpha</button>}{!viewingBeta && (admitted || betaSummary) && <><button type="button" className="ux-primary" onClick={onBeta}>{betaSummary ? 'Inspect Beta transfer →' : 'Try with Beta →'}</button>{!isPublicDemo && <a className="ux-secondary" href={knowledgeUrl}>View in knowledge</a>}{!isPublicDemo && <button type="button" className="ux-text-button" onClick={onShare}>Sharing details</button>}</>}<button className={admitted || viewingBeta ? 'ux-text-button' : 'ux-primary'} type="button" onClick={onEdit}>Edit and test again</button></div>
    {result.simulated && <p className="ux-model-note">{result.verification_report?.is_simulated === false ? 'Model reasoning simulated · independent SQLite verification real' : 'This run includes simulated behavior. See raw data for details.'}</p>}
    <nav className="ux-result-tabs" aria-label="Result sections" data-tour="evidence">{tabs.map(t => <button type="button" key={t} aria-current={tab === t ? 'page' : undefined} onClick={() => setTab(t)}>{t}</button>)}</nav>
    {tab === 'Summary' && <><div className="ux-summary-grid"><div>{loading ? <p role="status">Loading recorded measurements…</p> : first ? <ActionChart payload={first.payload}/> : <p className="ux-muted">No independent measurements are available for this result.</p>}{error && <p role="alert">{error} <button className="ux-text-button" onClick={retry}>Retry evidence</button></p>}</div><div className="ux-scope"><h3>Where this applies</h3><p>{selectedScope || 'Scope unavailable'}</p><ul><li><span aria-hidden="true">{first && recordOf(first.payload.metrics).correct === 1 ? '✓' : '•'}</span>{first ? booleanLabel(recordOf(first.payload.metrics).correct, 'Results unchanged', 'Result correctness failed') : 'Correctness evidence unavailable'}</li><li><span aria-hidden="true">•</span>{experiments.length ? `${experiments.length} distinct recorded fixture experiments` : 'Fixture coverage unavailable'}</li><li><span aria-hidden="true">•</span>Recommendation: {recommendation ? readable(recommendation) : 'Unavailable'}</li><li><span aria-hidden="true">•</span>Memory status: {lifecycle ? readable(lifecycle) : 'Unavailable'}</li></ul>{result.limitations.length > 0 && <div className="ux-limitations"><strong>Limits</strong><p>{result.limitations[0]}</p>{result.limitations.length > 1 && <details><summary>All limitations ({result.limitations.length})</summary><ul>{result.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul></details>}</div>}</div></div>
      <details className="ux-claims"><summary>Evaluated claims ({result.claims.length})</summary>{result.claims.length ? <div className="ux-claims-table"><table><thead><tr><th>Claim</th><th>Outcome</th><th>Details</th></tr></thead><tbody>{result.claims.map(claim => <tr key={claim.claim_id}><td>{claim.statement}</td><td><StatusBadge value={claim.verdict}/></td><td><button className="ux-text-button" onClick={() => setTab('Evidence')}>Open evidence</button></td></tr>)}</tbody></table></div> : <p className="ux-muted">No evaluated claims returned.</p>}</details></>}
    {tab === 'Evidence' && <div className="ux-evidence"><h3>Claim-level evidence</h3>{result.claims.map(claim => <article key={claim.claim_id} className="ux-evidence-claim"><div><strong>{claim.statement}</strong><StatusBadge value={claim.verdict}/></div><p>{claim.rationale ?? 'No rationale returned.'}</p>{claim.evidence_ids.length > 0 && <small>Evidence: {claim.evidence_ids.join(', ')}</small>}</article>)}{loading && <p role="status">Loading evidence…</p>}{error && <p role="alert">{error} <button className="ux-text-button" onClick={retry}>Retry</button></p>}{experiments.map((e, i) => <ExperimentDetail key={i} evidence={e}/>)}{result.runbook_comparisons.length > 0 && <JsonBlock value={result.runbook_comparisons} summary="Runbook comparisons" open/>}{result.gamma_review && <JsonBlock value={result.gamma_review} summary="Gamma review"/>}<JsonBlock value={data} summary="All returned evidence records"/></div>}
    {tab === 'Run history' && <><h3>Recorded execution history</h3><ol className="ux-history">{result.state_history.map((s, i) => <li key={i}><strong>{readable(s.to_state)}</strong><p>{s.reason}</p><small>{s.at}</small></li>)}</ol>{result.memory_usage && <><h3>Retrieved knowledge</h3><p>{result.applied_lesson?.title ?? 'No applied lesson recorded.'}</p><JsonBlock value={result.memory_usage} summary="Memory usage details"/></>}<JsonBlock value={result.agent_run?.tool_results ?? []} summary="Tool calls and outcomes"/><JsonBlock value={result.trace_events} summary="Execution trace"/><JsonBlock value={result.agent_run?.model_metadata} summary="Provider metadata"/></>}
    {tab === 'Transfer' && <>{result.candidate&&<LessonBoundary lessonId={result.candidate.lesson_id} version={result.candidate.version} bundledContract={bundledContract} bundledLineage={bundledLineage}/>}<TransferAudit taskId={bundledDecisions !== undefined ? undefined : result.task_id} recorded={bundledDecisions}/></>}
    {tab === 'Raw data' && <ResultView result={result}/>}
  </section>;
}
