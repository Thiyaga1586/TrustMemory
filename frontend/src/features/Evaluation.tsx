import {ResearchResults} from './transfer/ResearchResults';
import { useEffect, useState } from 'react';
import { request } from '../api/client';
import { apiKeyStore } from './memory/api';
import { JsonBlock } from '../components/shared/JsonBlock';
import { ErrorBanner } from '../components/shared/ErrorBanner';
import './evaluation.css';

type Metric = { value: number | null; numerator: number; denominator: number; repeat_min?: number; repeat_max?: number };
type Spread = { median: number | null; min: number | null; max: number | null; reached: number };
type Measurement = Metric | Spread | number | null;
type Policy = 'no_sharing' | 'unchecked_sharing' | 'trustmemory';
type Metrics = Partial<Record<Policy, Record<string, Measurement>>>;
type History = { run_id: string; dataset_version: string; expanded?: boolean; modified_at?: number };
type CaseRow = {
  case_id: string; category: string; split: string; expected_admission: 'ADMIT' | 'BLOCK'; admitted: boolean;
  status: string; latency_ms: number; fixture_id?: string; label_rationale?: string; expected_claim_verdict?: string;
  claim_assessments?: { verdict: string }[];
};
type CurvePoint = { task: number; success_rate: number; rolling_success: number };
type Repeat = {
  seed: number; regime: Policy; tasks: unknown[]; metrics: { learning_curve?: CurvePoint[] };
  agents: Record<string, { learning_curve?: CurvePoint[]; join_at_task: number; tasks_to_80_percent: number | null }>;
};
type Expanded = { version: string; seeds: number[]; tasks_per_repeat: number; metrics: Metrics; limitations?: string[]; repetitions?: Repeat[] };
type Verification = {
  overall?: Record<string, unknown>; development?: unknown; holdout?: unknown; latency_ms?: unknown; service_errors?: number;
  by_category?: Record<string, { accuracy?: Metric; false_acceptance?: Metric }>; cases?: CaseRow[]; claim_classification?: unknown;
  contradictory_pairs?: unknown;
};
type Report = {
  run_id: string; dataset_version: string; dataset_sha256?: string; config: Record<string, unknown>; limitations: string[];
  verification: Verification; population: { metrics: Metrics; cases: unknown; trustmemory_lifts: unknown }; expanded_population?: Expanded;
};
const policies: Policy[] = ['no_sharing', 'unchecked_sharing', 'trustmemory'];
const names = ['No sharing', 'Unchecked sharing', 'TrustMemory'];
const policyColors = ['#807b71', '#ae512e', '#174c3c'];
const descriptions = ['Each agent learns alone.', 'Lessons pass between agents as received.', 'Evidence and scope govern reuse.'];
const labels: Record<string, string> = {
  task_success: 'Task success', knowledge_transfer: 'Knowledge transfer', cold_agent_success: 'Cold-agent success',
  cold_agent_transfer: 'Cold-agent transfer', holdout_success: 'Holdout success', harmful_retrieval: 'Harmful retrieval',
  duplicate_work: 'Repeated work', duplicate_diagnostic_steps: 'Repeated diagnostic steps', tasks_to_80_percent: 'Tasks to reach 80%',
  retrieval_hit_at_3: 'Retrieval hit@3', false_acceptance: 'False acceptance', diagnostic_steps: 'Diagnostic steps',
  action_attempts: 'Action attempts', private_recalls: 'Private recalls', latency_ms: 'Median latency (ms)', mrr_at_3: 'Mean reciprocal rank',
};
const originalKeys = ['task_success','knowledge_transfer','harmful_retrieval','duplicate_work','duplicate_diagnostic_steps','tasks_to_80_percent','retrieval_hit_at_3','mrr_at_3','false_acceptance','diagnostic_steps','action_attempts'];
const expandedKeys = ['task_success','knowledge_transfer','cold_agent_success','cold_agent_transfer','holdout_success','harmful_retrieval','false_acceptance','duplicate_diagnostic_steps','diagnostic_steps','action_attempts','private_recalls','tasks_to_80_percent','latency_ms'];
function humanize(value: string) { return value.replaceAll('_', ' ').toLowerCase(); }
function format(value: Measurement | undefined) {
  if (value == null) return '—';
  if (typeof value === 'number') return String(Math.round(value * 100) / 100);
  if ('median' in value) return value.median == null ? 'Not reached' : `${Number(value.median.toFixed(1))}${value.min !== value.max ? ` (${Number(value.min?.toFixed(1))}–${Number(value.max?.toFixed(1))})` : ''}`;
  return value.value == null ? 'N/A' : `${(100 * value.value).toFixed(1)}% (${value.numerator}/${value.denominator})`;
}
function isRatio(value: unknown): value is Metric {
  return typeof value === 'object' && value !== null && 'numerator' in value && 'denominator' in value && 'value' in value;
}
function MetricStrip({verification}: {verification: Verification}) {
  const overall = verification.overall;
  const entries = [
    ['Correct decisions', overall?.accuracy], ['False acceptance', overall?.false_acceptance],
    ['Decision coverage', overall?.decision_coverage],
  ] as const;
  return <div className="eval-metric-strip">{entries.map(([label, metric]) => <div key={label}><span>{label}</span><strong>{isRatio(metric) ? `${metric.numerator}/${metric.denominator}` : '—'}</strong><small>{isRatio(metric) && metric.value !== null ? `${(metric.value * 100).toFixed(1)}% of cases` : 'Unavailable'}</small></div>)}</div>;
}
function PolicyComparison({metrics, keys}: {metrics: Metrics; keys: string[]}) {
  return <div className="eval-table-wrap" tabIndex={0} role="region" aria-label="Policy measurement comparison"><table className="eval-table"><thead><tr><th scope="col">Measured outcome</th>{names.map((name, i) => <th scope="col" key={name}><span className="eval-policy-marker" style={{background: policyColors[i]}}/>{name}</th>)}</tr></thead><tbody>{keys.filter(key => policies.some(p => metrics[p]?.[key] !== undefined)).map(key => <tr key={key}><th scope="row">{labels[key] ?? humanize(key)}</th>{policies.map(p => <td key={p}>{format(metrics[p]?.[key])}</td>)}</tr>)}</tbody></table></div>;
}
function MetricTracks({metrics}: {metrics: Metrics}) {
  const selected = ['task_success','knowledge_transfer','harmful_retrieval'];
  return <div className="eval-trackset" aria-label="Comparison chart">{selected.map(key => <section className="eval-track-group" key={key}><h3>{labels[key]}</h3>{policies.map((policy, index) => {
    const metric = metrics[policy]?.[key];
    const ratio = isRatio(metric) ? metric.value : null;
    return <div className="eval-track" key={policy}><span>{names[index]}</span><div className="eval-track-rail" aria-hidden="true">{[0, .25, .5, .75, 1].map(x => <i key={x} style={{left: `${x * 100}%`}}/>)}{ratio !== null && <div className="eval-track-fill" style={{width: `${Math.max(0, Math.min(1, ratio)) * 100}%`, background: policyColors[index]}}/>}</div><strong>{format(metric)}</strong></div>;
  })}</section>)}</div>;
}
function Insight({metrics}: {metrics: Metrics}) {
  const values = policies.map(p => metrics[p]?.task_success);
  const tied = values.every(isRatio) && new Set(values.map(v => (v as Metric).value)).size === 1;
  const transfer = metrics.trustmemory?.knowledge_transfer;
  const harmful = metrics.trustmemory?.harmful_retrieval;
  return <aside className="eval-insight"><span className="eval-insight-symbol" aria-hidden="true"><svg viewBox="0 0 60 60"><circle cx="23" cy="30" r="17" fill="none" stroke="currentColor" strokeWidth="3"/><path d="M30 30H45M39 24l6 6-6 6" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round"/></svg></span><h3>{tied ? 'Task success is tied.' : 'See what sharing changed.'}</h3><p>Transfer measures successful reuse of compatible knowledge, while harmful retrieval tracks advice that should not reach an agent.</p><dl><div><dt>TrustMemory transfer</dt><dd>{format(transfer)}</dd></div><div><dt>Harmful retrieval</dt><dd>{format(harmful)}</dd></div></dl></aside>;
}
function CasesTable({rows = []}: {rows?: CaseRow[]}) {
  const [selected, setSelected] = useState<CaseRow | null>(null);
  const [query, setQuery] = useState('');
  const [split, setSplit] = useState('all');
  const filtered = rows.filter(row => (split === 'all' || row.split === split) && [row.case_id, row.category, row.status, row.fixture_id].join(' ').toLowerCase().includes(query.toLowerCase()));
  return <section className="eval-section"><div className="eval-section-heading"><div><h2>Test cases</h2><p>Inspect the expected admission decision, observed verdict and supporting evidence.</p></div><span className="eval-count">{filtered.length} of {rows.length}</span></div><div className="eval-filter"><label>Find a case<input value={query} onChange={e=>setQuery(e.target.value)} placeholder="Category, case ID or status"/></label><label>Data split<select value={split} onChange={e=>setSplit(e.target.value)}><option value="all">All cases</option><option value="development">Development</option><option value="holdout">Holdout</option></select></label></div><div className="eval-table-wrap" tabIndex={0} role="region" aria-label="Verification cases"><table className="eval-table"><thead><tr>{['Case','Category','Split','Expected','Observed','Status','Details'].map(x=><th scope="col" key={x}>{x}</th>)}</tr></thead><tbody>{filtered.map(row => <tr key={row.case_id}><th scope="row">{row.case_id}</th><td>{humanize(row.category)}</td><td>{row.split}</td><td>{row.expected_admission === 'ADMIT' ? 'Admit' : 'Block'}</td><td>{row.admitted ? 'Admitted' : 'Blocked'}</td><td><span className={`eval-status ${row.admitted ? 'is-admitted' : 'is-blocked'}`}>{humanize(row.status)}</span></td><td><button type="button" className="eval-text-button" onClick={()=>setSelected(row)} aria-label={`Inspect ${row.case_id}`}>Inspect ↗</button></td></tr>)}</tbody></table>{filtered.length === 0 && <p className="eval-empty">No matching cases.</p>}</div>{selected && <div className="eval-case-detail"><div className="eval-section-heading"><h3>{selected.case_id} · {humanize(selected.category)}</h3><button className="eval-text-button" onClick={()=>setSelected(null)}>Close details ×</button></div><p>{selected.label_rationale ?? 'Inspect the recorded case below.'}</p><JsonBlock value={selected} summary="Complete case record" open/></div>}</section>;
}
function ClaimsMatrix({value}: {value: unknown}) {
  const matrix = (value as {confusion_matrix?: Record<string, Record<string, number>>})?.confusion_matrix;
  return <section className="eval-section"><h2>Claim assessments</h2><p>Diagonal cells count cases where the observed classification matched the expected classification.</p>{matrix ? <><div className="eval-table-wrap" tabIndex={0} role="region" aria-label="Claim confusion matrix"><table className="eval-table"><thead><tr><th>Expected ↓ / observed →</th>{Object.keys(Object.values(matrix)[0] ?? {}).map(x=><th key={x}>{humanize(x)}</th>)}</tr></thead><tbody>{Object.entries(matrix).map(([key,row])=><tr key={key}><th>{humanize(key)}</th>{Object.entries(row).map(([observed,count])=><td key={observed} className={observed===key?'matrix-diagonal':''}>{count}</td>)}</tr>)}</tbody></table></div><JsonBlock value={value} summary="Claim precision, recall and full matrix"/></> : <p>No claim matrix in this report.</p>}</section>;
}
function CategoryBreakdown({value}: {value: Verification['by_category']}) {
  return <section className="eval-section"><h2>Results by contribution type</h2>{value ? <div className="eval-table-wrap" tabIndex={0} role="region" aria-label="Benchmark category results"><table className="eval-table"><thead><tr><th>Category</th><th>Correct admission decisions</th><th>False acceptance</th></tr></thead><tbody>{Object.entries(value).map(([category, result])=><tr key={category}><th>{humanize(category)}</th><td>{format(result.accuracy)}</td><td>{format(result.false_acceptance)}</td></tr>)}</tbody></table></div> : <p>No category results in this run.</p>}</section>;
}
function LearningCurves({expanded}: {expanded: Expanded}) {
  const runs = expanded.repetitions ?? [];
  const [seed,setSeed] = useState(expanded.seeds[0] ?? 0);
  const selected = runs.filter(r => r.seed === seed && r.metrics.learning_curve?.length);
  if (!selected.length) return null;
  const width=680, height=200, pad=24;
  return <section className="eval-section"><div className="eval-section-heading"><div><h2>Learning over time</h2><p>Cumulative task success in the selected repeated schedule.</p></div><label>Schedule seed<select value={seed} onChange={e=>setSeed(Number(e.target.value))}>{expanded.seeds.map(s=><option key={s} value={s}>{s}</option>)}</select></label></div><div className="eval-curve"><svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Cumulative task success across the three selected policy runs"><title>Cumulative task success over time</title>{[0,.25,.5,.75,1].map(v=><g key={v}><line x1="45" x2={width-pad} y1={pad+(1-v)*(height-2*pad)} y2={pad+(1-v)*(height-2*pad)} stroke="#d8d2b6"/><text x="4" y={pad+(1-v)*(height-2*pad)+4}>{Math.round(v*100)}%</text></g>)}{selected.map(run=>{const points=run.metrics.learning_curve!;return <polyline key={run.regime} points={points.map(p=>`${45+(p.task-1)*(width-45-pad)/Math.max(points.length-1,1)},${pad+(1-p.success_rate)*(height-2*pad)}`).join(' ')} fill="none" stroke={policyColors[policies.indexOf(run.regime)]} strokeWidth="3" strokeDasharray={run.regime==='no_sharing'?'7 4':run.regime==='unchecked_sharing'?'2 4':undefined}/>})}<text x="45" y={height-3}>Task 1</text><text x={width-90} y={height-3}>Task {expanded.tasks_per_repeat}</text></svg><div className="eval-curve-legend">{names.map((n,i)=><span key={n}><i style={{background:policyColors[i]}}/>{n}</span>)}</div></div><JsonBlock value={selected.map(r=>({regime:r.regime,agents:r.agents,curve:r.metrics.learning_curve}))} summary="Accessible curve data and per-agent results"/></section>;
}
function Config({report}: {report: Report}) {
  return <section className="eval-section"><h2>Run configuration</h2><p>Recorded metadata for reproducibility and interpreting results.</p><dl className="eval-config"><div><dt>Dataset version</dt><dd>{report.dataset_version}</dd></div><div><dt>Run ID</dt><dd>{report.run_id}</dd></div>{report.dataset_sha256&&<div><dt>Dataset SHA-256</dt><dd>{report.dataset_sha256}</dd></div>}{Object.entries(report.config).filter(([,v])=>typeof v!=='object').map(([key,value])=><div key={key}><dt>{humanize(key)}</dt><dd>{String(value)}</dd></div>)}</dl><JsonBlock value={{config:report.config,dataset_version:report.dataset_version,run_id:report.run_id}} summary="Raw run configuration"/><JsonBlock value={{development:report.verification.development,holdout:report.verification.holdout,latency:report.verification.latency_ms,errors:report.verification.service_errors}} summary="Development, holdout and latency"/><h3>Limitations</h3><ul className="eval-limits">{[...report.limitations,...(report.expanded_population?.limitations??[])].map((x,i)=><li key={i}>{x}</li>)}</ul></section>;
}

export function Evaluation() {
  const hasKey = Boolean(apiKeyStore.get());
  const [report,setReport] = useState<Report|null>(null);
  const [history,setHistory] = useState<History[]>([]);
  const [id,setId] = useState('');
  const [loading,setLoading] = useState<'run'|'load'|null>(hasKey?'load':null);
  const [error,setError] = useState<Error|null>(null);
  const [tab,setTab] = useState<'Summary'|'Learning curves'|'Cases'|'Configuration'>('Summary');
  const [study,setStudy] = useState<'original'|'expanded'>('expanded');
  useEffect(()=>{if(!hasKey){setLoading(null);return}let active=true;request<{runs:History[]}>('/evaluation/runs').then(async x=>{if(!active)return;setHistory(x.runs);if(x.runs[0]){const r=await request<Report>(`/evaluation/${x.runs[0].run_id}`);if(active){setReport(r);setId(r.run_id);}}}).catch(e=>{if(active)setError(e as Error)}).finally(()=>{if(active)setLoading(null)});return()=>{active=false}},[hasKey]);
  async function run() {
    setLoading('run');setError(null);
    try {
      const next=await request<Report>('/evaluation/run',{method:'POST',body:JSON.stringify({idempotency_key:`ui_${crypto.randomUUID()}`})});
      setReport(next);setId(next.run_id);setStudy(next.expanded_population?'expanded':'original');setTab('Summary');
      setHistory(previous=>[{run_id:next.run_id,dataset_version:next.dataset_version,expanded:!!next.expanded_population,modified_at:Date.now()/1000},...previous.filter(x=>x.run_id!==next.run_id)]);
    } catch(e) {setError(e as Error)} finally {setLoading(null)}
  }
  async function load() {
    setLoading('load');setError(null);
    try{const next=await request<Report>(`/evaluation/${encodeURIComponent(id)}`);setReport(next);setStudy(next.expanded_population?'expanded':'original');}catch(e){setError(e as Error)}finally{setLoading(null)}
  }
  async function download(file: string) {
    if(!report)return;
    try{const key=sessionStorage.getItem('trustmemory.memory.apiKey');const response=await fetch(`/api/v1/evaluation/${report.run_id}/export/${file}`,{headers:key?{Authorization:`Bearer ${key}`}:{}});if(!response.ok)throw new Error(`Export failed (${response.status})`);const url=URL.createObjectURL(await response.blob());const a=document.createElement('a');a.href=url;a.download=file;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}catch(e){setError(e as Error)}
  }
  const viewingExpanded=study==='expanded'&&!!report?.expanded_population;
  const metrics=viewingExpanded?report?.expanded_population?.metrics:report?.population.metrics;
  return <div className="eval-page"><header className="eval-header"><div><p className="eval-kicker">Evaluation center</p><h1>What changes when<br/>agents share?</h1><p>Same tasks and three memory policies. Compare what each agent learns, repeats or retrieves.</p></div>{hasKey && <button className="eval-primary" disabled={!!loading} onClick={run}>{loading==='run'?'Running…':'Run benchmark'}<span aria-hidden="true">↗</span></button>}</header>{!hasKey && <div className="ux-context" role="status"><strong>Public read-only benchmark preview</strong> <span>Recorded study results are expanded below. Running new server benchmarks requires an API key in Connection settings.</span></div>}<ResearchResults defaultOpen={!hasKey}/>
    <div className="eval-history"><label>Recorded runs<select value={history.some(r=>r.run_id===id)?id:''} onChange={e=>setId(e.target.value)}><option value="">Select a run</option>{history.map(r=><option key={r.run_id} value={r.run_id}>{r.modified_at?new Date(r.modified_at*1000).toLocaleString():r.dataset_version} · {r.expanded?'Expanded':'Original'} · {r.run_id.slice(-8)}</option>)}</select></label><label>Run ID<input value={id} onChange={e=>setId(e.target.value)} placeholder="benchmark_…"/></label><button className="eval-secondary" disabled={!!loading||!id} onClick={load}>Load report</button></div>
    {error&&<ErrorBanner error={error}/>}{loading&&<p className="eval-loading" role="status"><span aria-hidden="true"/>{loading==='run'?'Running database experiments and collecting results. This can take a minute.':'Loading recorded results…'}</p>}
    {report?<><div className="eval-report-meta"><span className="eval-source"><i/>Recorded experiment</span><span>Dataset {report.dataset_version}</span><span>{report.config.live_llm?'Live model reported':'Deterministic planner · real database execution'}</span><span className="eval-id" title={report.run_id}>Run {report.run_id.slice(-8)}</span></div><nav className="eval-tabs" aria-label="Evaluation report">{(['Summary','Learning curves','Cases','Configuration'] as const).map(t=><button key={t} onClick={()=>setTab(t)} aria-pressed={tab===t}>{t}</button>)}</nav>
      {tab==='Summary'&&metrics&&<><section className="eval-section"><div className="eval-section-heading"><div><h2>Compare the policies</h2><p>{viewingExpanded?`${report.expanded_population?.seeds.length} seeded repetitions · ${report.expanded_population?.tasks_per_repeat} tasks per policy per repeat`:'40-case original benchmark'}</p></div>{report.expanded_population&&<div className="eval-study-toggle" aria-label="Population experiment"><button onClick={()=>setStudy('original')} aria-pressed={!viewingExpanded}>Original</button><button onClick={()=>setStudy('expanded')} aria-pressed={viewingExpanded}>Expanded</button></div>}</div><div className="eval-policies">{names.map((name,i)=><div key={name}><span className="eval-policy-marker" style={{background:policyColors[i]}}/><div><b>{name}</b><p>{descriptions[i]}</p></div></div>)}</div><div className="eval-visual-grid"><MetricTracks metrics={metrics}/><Insight metrics={metrics}/></div><details className="eval-complete-metrics"><summary>All measurements and denominators</summary><PolicyComparison metrics={metrics} keys={viewingExpanded?expandedKeys:originalKeys}/></details>{viewingExpanded&&<p className="eval-help">Values in parentheses report denominators for rates and the minimum–maximum across repeats for median counts. N/A indicates no eligible denominator.</p>}</section><section className="eval-section"><div className="eval-section-heading"><div><h2>Independent verification</h2><p>Admission decisions across the labelled verification dataset.</p></div><button className="eval-text-button" onClick={()=>setTab('Cases')}>Inspect cases ↗</button></div><MetricStrip verification={report.verification}/><JsonBlock value={report.verification.overall} summary="Admission metrics and confusion matrix"/><JsonBlock value={report.verification.contradictory_pairs} summary="Contradictory contributions"/></section></>}
      {tab==='Learning curves'&&(report.expanded_population?<LearningCurves key={report.run_id} expanded={report.expanded_population}/>:<p>No repeated learning curves in this report.</p>)}
      {tab==='Cases'&&<><CategoryBreakdown value={report.verification.by_category}/><CasesTable rows={report.verification.cases}/><ClaimsMatrix value={report.verification.claim_classification}/><JsonBlock value={report.population.cases} summary="Original population task records"/>{report.expanded_population&&<JsonBlock value={report.expanded_population.repetitions} summary="Expanded task records, agent curves and outcomes"/>}</>}
      {tab==='Configuration'&&<Config report={report}/>}<section className="eval-downloads"><div><h3>Export this experiment</h3><p>Keep the measured data for reproducible comparisons.</p></div><div>{['report.json','report.md','verification.csv','population.csv',...(report.expanded_population?['expanded_population.csv']:[])].map(file=><button className="eval-secondary" key={file} onClick={()=>download(file)}>{file} ↓</button>)}</div></section></>:!loading&&<section className="eval-empty"><h2>Run or load an experiment.</h2><p>Measured comparisons, individual cases and evidence will appear here.</p></section>}
  </div>;
}
