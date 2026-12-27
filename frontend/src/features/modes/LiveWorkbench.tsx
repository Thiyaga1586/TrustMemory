import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { api, type ModeResult, type PublicDemoBudget, type PublicDemoExperimentResponse } from '../../api';
import { request } from '../../api/client';
import { apiKeyStore } from '../memory/api';
import type { TransferTrace } from '../transfer/TransferAudit';
import { ErrorBanner } from '../../components/shared/ErrorBanner';
import { actionFor, actions, buildPayload, fixtureLabel, type ActionId, type Fixture } from './liveExamples';
import type { ModeKey } from './ModeWorkbench';
import { appliedToMemory, ExperimentResult, readable, recordOf } from './ExperimentResult';
import './workbench.css';
import {AgentFlow} from '../../components/shared/AgentFlow';

type Runbook = { runbook_id: string; title: string };
type Stage = 'Prepare' | 'Run' | 'Review' | 'Share';
function readTourDraft(key: string) { try { return JSON.parse(sessionStorage.getItem(key) || 'null'); } catch { return null; } }
const stages: Stage[] = ['Prepare', 'Run', 'Review', 'Share'];
const modes: [ModeKey, string][] = [['mode2', 'Solve & verify'], ['mode1', 'Test a lesson'], ['mode3', 'Check a runbook']];
const examples: { fixture: string; title: string; text: string; subtitle: string; symbol: string }[] = [
  { fixture: 'fixture_sqlite_orders_v1', title: 'Slow query', text: 'Speed up a customer lookup on orders without changing the returned rows.', subtitle: 'Create an index', symbol: 'db' },
  { fixture: 'fixture_sqlite_analyze_v1', title: 'Stale statistics', text: 'Refresh stale planner statistics and measure whether the query improves.', subtitle: 'Refresh query planner', symbol: 'chart' },
  { fixture: 'fixture_sqlite_lock_v1', title: 'Temporary lock', text: 'Recover a temporarily locked transaction with bounded retries.', subtitle: 'Retry with backoff', symbol: 'lock' },
  { fixture: 'fixture_sqlite_cache_v1', title: 'Repeated reads', text: 'Cache repeated safe reads while preserving correct results and invalidating after writes.', subtitle: 'Cache a read query', symbol: 'layers' },
];

function ExampleIcon({ symbol }: { symbol: string }) {
  return <svg className="ux-example-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {symbol === 'db' ? <><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 4 16 4 16 0V5M4 12c0 4 16 4 16 0"/></> : symbol === 'chart' ? <><path d="M4 20v-5M10 20V9M16 20V4M22 20H2"/></> : symbol === 'lock' ? <><rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V6a4 4 0 0 1 8 0v4M12 15v2"/></> : <><path d="M3 7l9-5 9 5-9 5-9-5ZM3 12l9 5 9-5M3 17l9 5 9-5"/></>}
  </svg>;
}

function StepRail({ stage, result, onReview, onShare, onPrepare, loading }: { stage: Stage; result: ModeResult | null; onReview: () => void; onShare: () => void; onPrepare: () => void; loading: boolean }) {
  const active = stages.indexOf(stage);
  return <nav className="ux-step-rail" aria-label="Experiment progress"><p className="ux-mobile-step">{active + 1} of 4 · {stage}</p><ol>{stages.map((item, i) => {
    const canNavigate = !loading && (item === 'Prepare' || item === 'Review' && !!result || item === 'Share' && !!result && appliedToMemory(result));
    const done = i < active && (item !== 'Run' || Boolean(result));
    const onClick = item === 'Prepare' ? onPrepare : item === 'Review' ? onReview : onShare;
    return <li key={item} className={done ? 'ux-step-done' : i === active ? 'ux-step-current' : ''}><button type="button" disabled={!canNavigate} aria-current={i === active ? 'step' : undefined} onClick={onClick}><span aria-hidden="true">{done ? '✓' : i + 1}</span><b>{item}</b></button></li>;
  })}</ol></nav>;
}

function WhatNext({ mode, agent }: { mode: ModeKey; agent: string }) {
  return <aside className="ux-what-next" aria-label="What happens next"><h2>What happens next</h2><AgentFlow compact firstAgent={mode === 'mode3' ? 'Gamma' : agent === 'agent_beta' ? 'Beta' : 'Alpha'}/><ul className="ux-next-list"><li><span>1</span>{mode === 'mode1' ? 'The proposed lesson is evaluated.' : mode === 'mode3' ? 'Gamma reviews the lesson against the runbook.' : 'The selected agent proposes a fix.'}</li><li><span>2</span>Independent tests check the claims.</li><li><span>3</span>Eligible lessons enter shared memory.</li></ul><div className="ux-result-placeholder"><svg viewBox="0 0 100 64" width="100" height="64" aria-hidden="true"><path d="m2 59 30-32 25 32Z" fill="#d4e3aa"/><path d="m39 59 28-43 32 43Z" fill="#e7edcf" stroke="var(--ux-green)" strokeWidth="1.5"/><path d="M67 16V2h17l-5 6 5 6H67" fill="var(--ux-green)"/><path d="m88 2 5-2m-2 10 6 2" stroke="#a2ad47" strokeWidth="2"/></svg><p>Your measured results will appear here.</p></div></aside>;
}

export function LiveWorkbench({ initialMode = 'mode1', agentWorkspace = false }: { initialMode?: ModeKey; agentWorkspace?: boolean }) {
  const hasApiKey = Boolean(apiKeyStore.get());
  const preselect = new URLSearchParams(location.search).get('fixture');
  const snapshotKey = agentWorkspace ? 'trustmemory.tour.workspace' : 'trustmemory.tour.verification';
  const restored = useRef(readTourDraft(snapshotKey)).current;
  const [providerRoute,setProviderRoute]=useState<'auto'|'local'>('auto');
  const [localModel,setLocalModel]=useState<{model:string;available:boolean;reason?:string}|null>(null);
  const [demoCatalogMeta,setDemoCatalogMeta]=useState<{provider:string;provider_mode:'FAKE'|'LIVE';simulated:boolean;limits:PublicDemoBudget}|null>(null);
  const [includeBetaTransfer,setIncludeBetaTransfer]=useState(true);
  const [demoOutcome,setDemoOutcome]=useState<PublicDemoExperimentResponse|null>(null);
  const [viewingBeta,setViewingBeta]=useState(false);
  useEffect(()=>{if(!hasApiKey)return;request<{model:string;available:boolean;reason?:string}>('/providers/local').then(setLocalModel).catch(()=>setLocalModel(null))},[hasApiKey]);
  const [mode, setMode] = useState<ModeKey>(restored?.mode ?? initialMode);
  const [fixtures, setFixtures] = useState<Fixture[]>([]);
  const [fixtureId, setFixtureId] = useState('');
  const [action, setAction] = useState<ActionId>(restored?.action ?? 'create_index');
  const [description, setDescription] = useState(restored?.description ?? examples[0].text);
  const [agent, setAgent] = useState(restored?.agent ?? (new URLSearchParams(location.search).get('agent') === 'agent_beta' ? 'agent_beta' : 'agent_alpha'));
  const [kind, setKind] = useState(restored?.kind ?? 'draft');
  const [lessonText, setLessonText] = useState(restored?.lessonText ?? '');
  const [books, setBooks] = useState<Runbook[]>([]);
  const [bookId, setBookId] = useState(restored?.bookId ?? '');
  const [advanced, setAdvanced] = useState(restored?.advanced ?? '');
  const [editing, setEditing] = useState(restored?.editing ?? false);
  const [result, setResult] = useState<ModeResult | null>(restored?.result ?? null);
  const [stage, setStage] = useState<Stage>(restored?.stage === 'Run' ? 'Prepare' : restored?.stage ?? 'Prepare');
  const [loading, setLoading] = useState(false);
  const [fixtureError, setFixtureError] = useState<Error | null>(null);
  const [runbookError, setRunbookError] = useState<Error | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [catalogRetry, setCatalogRetry] = useState(0);
  const pending = useRef(false);
  const stageHeading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    let current = true;
    setFixtureError(null); setRunbookError(null);
    if (!hasApiKey) {
      api.demoCatalog().then(catalog => {
        if (!current) return;
        const items = catalog.fixtures as unknown as Fixture[];
        setFixtures(items);
        setBooks(catalog.runbooks as unknown as Runbook[]);
        setDemoCatalogMeta({ provider: catalog.provider, provider_mode: catalog.provider_mode, simulated: catalog.simulated, limits: catalog.limits });
        const selected = items.find(f => f.fixture_id === (preselect ?? restored?.fixtureId)) ?? items.find(f => f.fixture_id === examples[0].fixture) ?? items[0];
        if (selected) { setFixtureId(selected.fixture_id); setAction(actionFor(selected)); setDescription(restored?.description ?? examples.find(e => e.fixture === selected.fixture_id)?.text ?? examples[0].text); }
      }).catch(e => { if (current) setFixtureError(e instanceof Error ? e : new Error(String(e))); });
      return () => { current = false; };
    }
    request<Fixture[]>('/verification/fixtures').then(items => {
      if (!current) return;
      setFixtures(items);
      const selected = items.find(f => f.fixture_id === (preselect ?? restored?.fixtureId)) ?? items.find(f => f.fixture_id === examples[0].fixture) ?? items[0];
      if (selected) { setFixtureId(selected.fixture_id); setAction(actionFor(selected)); setDescription(restored?.description ?? examples.find(e => e.fixture === selected.fixture_id)?.text ?? examples[0].text); }
    }).catch(e => { if (current) setFixtureError(e instanceof Error ? e : new Error(String(e))); });
    request<Runbook[]>('/verification/runbooks').then(items => { if (current) setBooks(items); }).catch(e => { if (current) setRunbookError(e instanceof Error ? e : new Error(String(e))); });
    return () => { current = false; };
  }, [preselect, catalogRetry, hasApiKey]);

  useEffect(() => {
    const preserve = () => { try { sessionStorage.setItem(snapshotKey, JSON.stringify({mode,fixtureId,action,description,agent,kind,lessonText,bookId,advanced,editing,result,stage})); } catch {} };
    window.addEventListener('trustmemory:tour-leave', preserve);
    return () => window.removeEventListener('trustmemory:tour-leave', preserve);
  }, [mode,fixtureId,action,description,agent,kind,lessonText,bookId,advanced,editing,result,stage,snapshotKey]);
  useEffect(() => { try { sessionStorage.removeItem(snapshotKey); } catch {} }, [snapshotKey]);
  const fixture = fixtures.find(x => x.fixture_id === fixtureId);
  const suffix = ({ create_index: 'index', analyze_table: 'statistics', retry_with_backoff: 'locking', cache_read_query: 'cache' })[action];
  const book = books.find(x => x.runbook_id === bookId) || books.find(x => x.runbook_id.endsWith(suffix));
  const canRun = Boolean(fixture && (editing || description.trim().length >= 10) && (mode !== 'mode3' || book || editing) && (mode !== 'mode1' || kind === 'draft' || lessonText.trim() || editing) && !loading);
  const canShare = result !== null && appliedToMemory(result);

  function activateStage(next: Stage) {
    setStage(next);
    if (next !== 'Prepare') requestAnimationFrame(() => stageHeading.current?.focus({ preventScroll: true }));
  }

  function choose(id: string, selectExample = false) {
    setFixtureId(id);
    const f = fixtures.find(x => x.fixture_id === id);
    if (f) setAction(actionFor(f));
    const example = examples.find(x => x.fixture === id);
    if (selectExample && example) setDescription(example.text);
    setBookId(''); setEditing(false); setResult(null);
  }

  function selectMode(next: ModeKey) { setMode(next); setEditing(false); setResult(null); setDemoOutcome(null); setViewingBeta(false); setError(null); }
  function payload() {
    if (!fixture) throw new Error('Select a registered fixture.');
    return buildPayload(mode, fixture, action, description, agent, book, kind, lessonText);
  }

  async function run(event: FormEvent) {
    event.preventDefault();
    if (pending.current || !canRun) return;
    pending.current = true;
    setLoading(true); setError(null); setResult(null); setDemoOutcome(null); setViewingBeta(false); activateStage('Run');
    try {
      if (!hasApiKey) {
        if (!fixture) throw new Error('Select a registered fixture.');
        const demoRes = await api.runDemoExperiment({
          fixture_id: fixture.fixture_id,
          mode,
          description: description.trim(),
          include_beta_transfer: mode === 'mode2' ? includeBetaTransfer : false,
          lesson_kind: mode === 'mode1' && kind === 'text' ? 'text' : 'draft',
          lesson_text: mode === 'mode1' && kind === 'text' ? lessonText.trim() : undefined,
          runbook_id: mode === 'mode3' ? book?.runbook_id : undefined,
        });
        setDemoOutcome(demoRes);
        setDemoCatalogMeta(prev => prev ? { ...prev, limits: demoRes.budget } : prev);
        setResult(demoRes.primary);
        activateStage('Review');
        return;
      }
      const p = { ...(editing ? JSON.parse(advanced) : payload()), provider_route: providerRoute };
      const next = await (mode === 'mode1' ? api.runMode1(p) : mode === 'mode2' ? api.runMode2(p) : api.runMode3(p));
      setResult(next); activateStage('Review');
    } catch (e) { setError(e instanceof Error ? e : new Error(String(e))); setStage('Prepare'); }
    finally { setLoading(false); pending.current = false; }
  }

  function reset() {
    const first = fixtures.find(f => f.fixture_id === examples[0].fixture) ?? fixtures[0];
    if (first) choose(first.fixture_id, true);
    setMode(initialMode); setAgent('agent_alpha'); setKind('draft'); setLessonText(''); setAdvanced(''); setEditing(false); setError(null); setResult(null); setDemoOutcome(null); setViewingBeta(false);
  }

  function prepareBeta() {
    if (!hasApiKey && demoOutcome?.beta) {
      setViewingBeta(true);
      activateStage('Review');
      return;
    }
    if (!result || !appliedToMemory(result)) return;
    const recordedFixture = recordOf(result.candidate?.draft.action).fixture_id;
    if (typeof recordedFixture === 'string' && fixtures.some(f => f.fixture_id === recordedFixture)) choose(recordedFixture);
    setMode('mode2'); setAgent('agent_beta'); setEditing(false); setError(null); setResult(null); setStage('Prepare');
    setDescription('Try a related task using eligible verified knowledge from shared memory.');
  }

  const missing = !fixture ? 'Choose a registered fixture before running.' : !editing && description.trim().length < 10 ? 'Enter at least 10 characters in the task description.' : mode === 'mode3' && !book && !editing ? 'Choose a curated runbook.' : mode === 'mode1' && kind !== 'draft' && !lessonText.trim() && !editing ? 'Enter a lesson or trace.' : null;
  return <div className="ux-workbench" data-tour="workspace">
    <div className="ux-workbench-title"><div><p className="ux-overline">{agentWorkspace ? 'Workspace' : 'Verification lab'}</p><h1 ref={stageHeading} tabIndex={-1}>{stage === 'Prepare' ? 'Run your first experiment' : stage === 'Run' ? 'Running the experiment' : stage === 'Share' ? 'Share verified knowledge' : 'Review the experiment'}</h1><p>{stage === 'Prepare' ? 'Choose a problem. We will guide you through the rest.' : stage === 'Run' ? 'Waiting for the backend to return its measured results.' : stage === 'Share' ? 'The verified lesson is available to compatible agents.' : 'Understand the outcome, then choose what to do next.'}</p></div><StepRail stage={stage} result={result} onPrepare={() => setStage('Prepare')} onReview={() => activateStage('Review')} onShare={() => activateStage('Share')} loading={loading}/></div>
    {stage === 'Prepare' && <div className="ux-prepare-grid"><form className="ux-prepare-form" onSubmit={run}>
      {!hasApiKey && demoCatalogMeta && <div className="ux-context" role="status"><strong>{demoCatalogMeta.simulated ? 'Public Demo (Simulated provider)' : 'Public Live Demo · Real Groq + SQLite'}</strong> <span>Isolated per-request workspace (does not touch production memory). Remaining public runs today: {demoCatalogMeta.limits.remaining_today}/{demoCatalogMeta.limits.global_per_day_limit}.</span></div>}
      {(error || fixtureError) && <><ErrorBanner error={error || fixtureError}/>{fixtureError && <button type="button" className="ux-secondary" onClick={() => setCatalogRetry(x => x + 1)}>Reload fixtures</button>}</>}
      <fieldset className="ux-mode-field" data-tour="mode"><legend>What would you like to do?</legend><div className="ux-mode-options">{modes.map(([m, title]) => <button key={m} type="button" className="ux-mode-button" aria-pressed={mode === m} onClick={() => selectMode(m)}>{title}</button>)}</div></fieldset>
      <fieldset className="ux-example-field" data-tour="examples"><legend>Choose an example</legend><div className="ux-examples">{examples.map(example => {
        const available = fixtures.some(f => f.fixture_id === example.fixture);
        return <label key={example.fixture} className={`ux-example-row ${fixtureId === example.fixture ? 'ux-selected' : ''} ${!available ? 'ux-unavailable' : ''}`}><input name="experiment-example" type="radio" value={example.fixture} checked={fixtureId === example.fixture} disabled={!available} onChange={() => choose(example.fixture, true)}/><ExampleIcon symbol={example.symbol}/><strong>{example.title}</strong><small>{example.subtitle}</small></label>;
      })}</div>{!fixture && !fixtureError && <p role="status" className="ux-muted">Loading registered fixtures…</p>}</fieldset>
      <label className="ux-field" data-tour="task">Your task<textarea rows={3} required={!editing} minLength={editing ? undefined : 10} value={description} onChange={e => setDescription(e.target.value)}/></label>

      {mode === 'mode2' && (hasApiKey ? <fieldset className="ux-agent-field"><legend>Agent</legend><div className="ux-agent-options">{[['agent_alpha', 'Alpha', 'Diagnostics'], ['agent_beta', 'Beta', 'Reuse verified lessons']].map(([id, name, detail]) => <label key={id}><input type="radio" name="agent" checked={agent === id} value={id} onChange={() => setAgent(id)}/><strong>{name}</strong><small>{detail}</small></label>)}</div><button className="ux-text-button" type="button" onClick={() => selectMode('mode3')}>Review with Gamma instead ↗</button></fieldset> : <fieldset className="ux-agent-field"><legend>Agent sequence</legend><label className="checkbox-row"><input type="checkbox" checked={includeBetaTransfer} onChange={e => setIncludeBetaTransfer(e.target.checked)}/> <strong>Run Alpha → verification → Beta transfer</strong> <small>(same isolated temporary workspace)</small></label><button className="ux-text-button" type="button" onClick={() => selectMode('mode3')}>Review with Gamma instead ↗</button></fieldset>)}
      {mode === 'mode1' && <div className="ux-field"><label htmlFor="ux-lesson-kind">Lesson input</label><select id="ux-lesson-kind" value={kind} onChange={e => setKind(e.target.value)}><option value="draft">Structured lesson</option><option value="text">Free-text lesson</option>{hasApiKey && <option value="trace">External trace</option>}</select>{kind !== 'draft' && <label className="ux-field">Lesson or trace<textarea rows={4} required={!editing} value={lessonText} onChange={e => setLessonText(e.target.value)}/></label>}</div>}
      {mode === 'mode3' && <div className="ux-field"><p className="ux-muted">Gamma reviews the candidate and runbook. Independent verification executes any approved test action.</p>{runbookError && <ErrorBanner error={runbookError}/>}<label htmlFor="ux-runbook">Curated runbook</label><select required={!editing} id="ux-runbook" value={book?.runbook_id ?? ''} onChange={e => setBookId(e.target.value)}><option value="">Choose runbook</option>{books.map(b => <option value={b.runbook_id} key={b.runbook_id}>{b.title}</option>)}</select></div>}
      <details className="ux-advanced"><summary>Edit settings and advanced JSON</summary><div className="ux-context"><span>{fixture ? <>Database: SQLite · {readable(fixture.workload)} · {fixture.rows.toLocaleString()} rows</> : 'Select a fixture for its context.'}</span><span>{fixture && `Action: ${actions[action]}`}</span></div>{hasApiKey && <><label className="ux-field">Model routing<select value={providerRoute} onChange={e=>setProviderRoute(e.target.value as 'auto'|'local')}><option value="auto">Configured provider · automatic routing</option><option value="local">Local Ollama · {localModel?.model ?? 'Qwen3.5 9B'}</option></select></label>{providerRoute==='local'&&localModel?.available===false&&<p role="status">Local inference is unavailable. Start Ollama with the configured model.</p>}<label className="ux-field">Database fixture<select value={fixtureId} onChange={e => choose(e.target.value)} required={!editing}><option value="">Select fixture</option>{fixtures.map(f => <option key={f.fixture_id} value={f.fixture_id}>{fixtureLabel(f)} · {readable(f.workload)}</option>)}</select></label>{mode !== 'mode2' && <label className="ux-field">Proposed remediation<select value={action} onChange={e => { setAction(e.target.value as ActionId); setBookId(''); }}>{Object.entries(actions).map(([a, title]) => <option value={a} key={a}>{title}</option>)}</select></label>}<button type="button" className="ux-secondary" disabled={!fixture} onClick={() => { setAdvanced(JSON.stringify(payload(), null, 2)); setEditing(true); }}>Prepare editable request</button>{editing && <><p className="ux-muted">The editable request overrides form values until you select Use form values.</p><textarea aria-label="Advanced JSON request" className="mono" rows={12} value={advanced} onChange={e => setAdvanced(e.target.value)}/><button type="button" className="ux-secondary" onClick={() => setEditing(false)}>Use form values</button></>}</>}</details>
      <div className="ux-submit-row" data-tour="run"><button type="submit" className="ux-primary" disabled={!canRun}>Run experiment →</button><button type="button" className="ux-secondary" onClick={reset}>Reset</button></div>{missing && <p className="ux-muted" role="status">{missing}</p>}
    </form><WhatNext mode={mode} agent={agent}/></div>}
    {stage === 'Run' && <section className="ux-running" data-tour="result" aria-busy="true" role="status"><div className="ux-spinner" aria-hidden="true"/><h2>Running independent tests…</h2><p>The backend is working on the selected fixture. Results will appear when the run completes.</p></section>}
    {stage === 'Review' && result && <ExperimentResult
      key={(viewingBeta && demoOutcome?.beta ? demoOutcome.beta.request_id : result.request_id)}
      result={viewingBeta && demoOutcome?.beta ? demoOutcome.beta : result}
      fixture={fixture}
      onEdit={() => setStage('Prepare')}
      onBeta={prepareBeta}
      onShare={() => activateStage('Share')}
      bundledEvidence={demoOutcome ? (viewingBeta ? demoOutcome.beta_evidence : demoOutcome.evidence) : undefined}
      bundledDecisions={demoOutcome ? (demoOutcome.transfer_decisions as unknown as TransferTrace[]) : undefined}
      bundledContract={demoOutcome ? demoOutcome.contract : undefined}
      bundledLineage={demoOutcome ? demoOutcome.lineage : undefined}
      betaSummary={demoOutcome?.beta ?? null}
      viewingBeta={viewingBeta}
      onBackToAlpha={() => setViewingBeta(false)}
    />}
    {stage === 'Share' && canShare && result?.candidate && <section className="ux-share" data-tour="share"><div className="ux-status ux-success"><span>✓</span>Verified for this scope</div><h2>{String(result.candidate.draft.title ?? 'Verified lesson')}</h2><p>Memory applied the report and made this lesson eligible for compatible new tasks.</p><div className="ux-action-row"><button type="button" className="ux-primary" onClick={prepareBeta}>Try with Beta →</button><a className="ux-secondary" href={`/knowledge.html#lesson=${encodeURIComponent(result.candidate.lesson_id)}&v=${result.candidate.version}`}>View in knowledge</a><button type="button" className="ux-text-button" onClick={() => activateStage('Review')}>Back to evidence</button></div></section>}
  </div>;
}
