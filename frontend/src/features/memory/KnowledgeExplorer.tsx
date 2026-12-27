import { useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Badge, StatusBadge } from "../../components/shared/Badge";
import { apiKeyStore, isAuthError, memoryApi } from "./api";
import { EmptyState, Loading, OffsetPager, RemoteError } from "./ExplorerStates";
import { parseSelection, selectionHash } from "./format";
import { ApiKeyPanel } from "./ApiKeyPanel";
import { LessonDetail } from "./LessonDetail";
import { MemoryShell } from "./MemoryShell";
import { LESSON_TIERS, LIFECYCLE_STATUSES } from "./types";
import type { LessonTier, LifecycleStatus } from "./types";
import { useRemote } from "./useRemote";
import "./memory-polish.css";

const PAGE_SIZES = [5, 10, 25, 50, 100];

interface Filters {
  q: string;
  lifecycleStatus: LifecycleStatus | "";
  memoryTier: LessonTier | "";
  limit: number;
}

const EMPTY_FILTERS: Filters = { q: "", lifecycleStatus: "VERIFIED", memoryTier: "", limit: 5 };

export function KnowledgeExplorer() {
  const [apiKey, setApiKey] = useState(() => apiKeyStore.get());
  const api = useMemo(() => memoryApi(apiKey), [apiKey]);

  const [draft, setDraft] = useState<Filters>(EMPTY_FILTERS); // what the form shows
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS); // what was last applied
  const [offset, setOffset] = useState(0);
  const [engine,setEngine]=useState('');
  const [workload,setWorkload]=useState('');
  const [action,setAction]=useState('');
  const [map,setMap]=useState(false);
  const [selection, setSelection] = useState(() => parseSelection(window.location.hash));
  const detailRef = useRef<HTMLDivElement>(null);
  const selectLesson = (lessonId:string) => {
    setSelection({lessonId,version:null});
    if (window.matchMedia("(max-width:900px)").matches) requestAnimationFrame(()=>detailRef.current?.scrollIntoView({block:"start"}));
  };

  // Keep the selected lesson in the URL hash so a view can be bookmarked or shared.
  useEffect(() => {
    const hash = selectionHash(selection?.lessonId ?? null, selection?.version ?? null);
    if (hash !== window.location.hash) {
      window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}${hash}`);
    }
  }, [selection]);
  useEffect(() => {
    const onHash = () => setSelection(parseSelection(window.location.hash));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const hasKey = Boolean(apiKey);
  const status = useRemote((signal) => api.status(signal), [api], hasKey);
  const results = useRemote(
    (signal) =>
      api.explore(
        { q: filters.q, lifecycleStatus: filters.lifecycleStatus, memoryTier: filters.memoryTier, limit: filters.limit, offset },
        signal,
      ),
    [api, filters, offset],
    hasKey,
  );
  useEffect(()=>{const refresh=()=>results.reload();window.addEventListener('trustmemory:lesson-revoked',refresh);return()=>window.removeEventListener('trustmemory:lesson-revoked',refresh)},[results.reload]);

  function apply(next: Filters) {
    setDraft(next);
    setFilters(next);
    setOffset(0);
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    apply({ ...draft, q: draft.q.trim() });
  }

  const visible=results.data?.lessons.filter(x=>(!engine||x.record.draft.scope.database_engine===engine)&&(!workload||x.record.draft.scope.workload_profile===workload)&&(!action||x.record.draft.action.action_id===action))??[];
  const localFilters=Boolean(engine||workload||action);
  const searching = filters.q.length > 0;
  const needsKey = !hasKey || isAuthError(status.error) || isAuthError(results.error);

  return (
    <MemoryShell
      title="Knowledge Explorer"
      current="knowledge"
      status={
        <>
          {status.data ? (
            <>
              <Badge tone="live">memory: {status.data.memory_mode}</Badge>
              <Badge tone={status.data.schema_up_to_date ? "success" : "danger"}>
                schema v{status.data.schema_version}
              </Badge>
              <Badge tone={status.data.search_index.in_sync ? "success" : "warning"}>
                {status.data.search_index.in_sync ? "search index in sync" : "search index out of sync"}
              </Badge>
              <span className="small mono explorer-header-meta" title="Verification policy">
                {status.data.verification_policy_version}
              </span>
            </>
          ) : (
            <span className="muted small">{status.loading ? "Checking memory service…" : "Memory service not connected"}</span>
          )}
        </>
      }
      footer="Read-only view of Member 2 collective memory. Lifecycle status is assigned only by collective memory; trust and freshness are recomputed from stored evidence on every request."
    >
        {needsKey && <details className="memory-access" open><summary>API access settings</summary><ApiKeyPanel
          apiKey={apiKey}
          highlight={needsKey}
          onSave={(value) => {
            apiKeyStore.set(value);
            setApiKey(value);
          }}
        /></details>}

        <section className="card memory-filters" aria-label="Search lessons">
          <form className="controls-row" onSubmit={onSubmit} role="search">
            <label className="grow">
              Search lessons
              <input
                type="text"
                value={draft.q}
                maxLength={500}
                placeholder="e.g. index slow lookup orders"
                onChange={(event) => setDraft({ ...draft, q: event.target.value })}
              />
            </label>
            <label>
              Lifecycle status
              <select
                value={draft.lifecycleStatus}
                onChange={(event) => apply({ ...draft, lifecycleStatus: event.target.value as Filters["lifecycleStatus"] })}
              >
                <option value="">Any status</option>
                {LIFECYCLE_STATUSES.map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Tier
              <select
                value={draft.memoryTier}
                onChange={(event) => apply({ ...draft, memoryTier: event.target.value as Filters["memoryTier"] })}
              >
                <option value="">Any tier</option>
                {LESSON_TIERS.map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Page size
              <select value={draft.limit} onChange={(event) => apply({ ...draft, limit: Number(event.target.value) })}>
                {PAGE_SIZES.map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>
            </label>
            <div className="button-row">
              <button type="submit" className="btn btn-primary">
                Search
              </button>
              <button type="button" className="btn" onClick={() => { apply(EMPTY_FILTERS); setEngine(''); setWorkload(''); setAction(''); }}>
                Clear
              </button>
            </div>
          </form>
          <details className="memory-more-filters"><summary>More filters and view options</summary><div className="controls-row page-filter"><label>Engine<select value={engine} onChange={e=>setEngine(e.target.value)}><option value="">Any engine</option>{['SQLITE','POSTGRESQL','MYSQL','SQLSERVER','ORACLE'].map(x=><option key={x}>{x}</option>)}</select></label><label>Workload<select value={workload} onChange={e=>setWorkload(e.target.value)}><option value="">Any workload</option>{['READ_HEAVY','WRITE_HEAVY','MIXED'].map(x=><option key={x}>{x}</option>)}</select></label><label>Action<select value={action} onChange={e=>setAction(e.target.value)}><option value="">Any action</option>{['create_index','analyze_table','retry_with_backoff','cache_read_query'].map(x=><option key={x}>{x}</option>)}</select></label><button className="btn" onClick={()=>setMap(!map)}>{map?'Hide relationship map':'Show relationship map'}</button></div></details>
          {localFilters&&<p className="muted small">Filtering the current result page ({visible.length} matches). Change page to inspect more lessons.</p>}
          {map&&<div className="knowledge-map"><span className="map-node">Shared memory</span><span className="map-connector"/><div>{visible.map(x=><button key={x.record.lesson_id} type="button" className="btn map-lesson" onClick={()=>selectLesson(x.record.lesson_id)}>{x.record.draft.title}</button>)}</div></div>}
        </section>

        <div className={`explorer-layout memory-workspace ${selection ? "explorer-layout-split" : ""}`}>
          <section className="card explorer-list" aria-label="Lessons" aria-busy={results.loading}>
            <div className="section-title-row">
              <h3>{searching ? `Results for “${filters.q}”` : "Lessons"}</h3>
              {results.loading && results.data ? <span className="muted small">Updating…</span> : null}
            </div>
            {!hasKey ? (
              <EmptyState>
                <p>Persisted production memory requires an evaluator API key in API access settings above.</p>
                <p><a className="text-link" href="/?page=agents">Run an isolated live Groq experiment without credentials →</a></p>
              </EmptyState>
            ) : null}
            {results.loading && !results.data ? <Loading label="Loading lessons…" /> : null}
            {results.error ? (
              <RemoteError error={results.error} title="Could not load lessons" onRetry={results.reload} />
            ) : null}
            {results.data && visible.length === 0 ? (
              <EmptyState>
                {offset > 0
                  ? "No more lessons on this page."
                  : searching
                    ? "No lessons match this search. Try fewer or different words, or clear the filters."
                    : filters.lifecycleStatus || filters.memoryTier
                      ? "No lessons match these filters."
                      : "Collective memory has no lessons yet."}
              </EmptyState>
            ) : null}
            {results.data && visible.length > 0 ? (
              <>
                <ul className="memory-result-list lesson-heading-list" aria-label="Search results">
                  {visible.map((hit) => {
                    const active = selection?.lessonId === hit.record.lesson_id;
                    return (
                      <li key={hit.record.lesson_id} className={active ? "memory-result-active" : undefined}>
                        <button className="memory-result" type="button" aria-expanded={active}
                          aria-controls="selected-lesson" onClick={() => active ? setSelection(null) : selectLesson(hit.record.lesson_id)}>
                          <span className="memory-result-icon" aria-hidden="true">{hit.record.draft.action.action_id === 'create_index' ? '≋' : hit.record.draft.action.action_id === 'retry_with_backoff' ? '↻' : '◇'}</span>
                          <span className="memory-result-main"><strong>{hit.record.draft.title.replaceAll('_',' ')}</strong>
                          </span>
                          <span className="memory-result-end"><StatusBadge value={hit.record.lifecycle_status}/><span className="lesson-open-hint">{active ? 'Close −' : 'View lesson +'}</span></span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </>
            ) : null}
            {results.data && (results.data.count > 0 || offset > 0) ? (
              <OffsetPager
                label="Lesson pages"
                offset={results.data.offset}
                limit={results.data.limit}
                count={results.data.count}
                hasMore={results.data.has_more}
                nextOffset={results.data.next_offset}
                loading={results.loading}
                onChange={setOffset}
              />
            ) : null}
          </section>

          {selection ? (
            <div id="selected-lesson" ref={detailRef} className="memory-inspector"><LessonDetail
              key={selection.lessonId}
              api={api}
              lessonId={selection.lessonId}
              version={selection.version}
              onSelectVersion={(version) => setSelection({ lessonId: selection.lessonId, version })}
              onClose={() => setSelection(null)}
            /></div>
          ) : null}
        </div>
    </MemoryShell>
  );
}
