import { useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { Badge, StatusBadge } from "../../components/shared/Badge";
import { apiKeyStore, isAuthError, memoryApi } from "./api";
import { EmptyState, Loading, OffsetPager, RemoteError } from "./ExplorerStates";
import { formatDateTime, formatScore, parseSelection, selectionHash, tierTone } from "./format";
import { ApiKeyPanel } from "./ApiKeyPanel";
import { LessonDetail } from "./LessonDetail";
import { MemoryShell } from "./MemoryShell";
import { LESSON_TIERS, LIFECYCLE_STATUSES } from "./types";
import type { LessonTier, LifecycleStatus } from "./types";
import { useRemote } from "./useRemote";

const PAGE_SIZES = [10, 25, 50, 100];

interface Filters {
  q: string;
  lifecycleStatus: LifecycleStatus | "";
  memoryTier: LessonTier | "";
  limit: number;
}

const EMPTY_FILTERS: Filters = { q: "", lifecycleStatus: "VERIFIED", memoryTier: "", limit: 25 };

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

  const status = useRemote((signal) => api.status(signal), [api]);
  const results = useRemote(
    (signal) =>
      api.explore(
        { q: filters.q, lifecycleStatus: filters.lifecycleStatus, memoryTier: filters.memoryTier, limit: filters.limit, offset },
        signal,
      ),
    [api, filters, offset],
  );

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
  const needsKey = isAuthError(status.error) || isAuthError(results.error);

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
        <ApiKeyPanel
          apiKey={apiKey}
          highlight={needsKey}
          onSave={(value) => {
            apiKeyStore.set(value);
            setApiKey(value);
          }}
        />

        <section className="card" aria-label="Search lessons">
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
              <button type="button" className="btn" onClick={() => apply(EMPTY_FILTERS)}>
                Clear
              </button>
            </div>
          </form>
          <div className="controls-row page-filter"><label>Engine<select value={engine} onChange={e=>setEngine(e.target.value)}><option value="">Any engine</option>{['SQLITE','POSTGRESQL','MYSQL','SQLSERVER','ORACLE'].map(x=><option key={x}>{x}</option>)}</select></label><label>Workload<select value={workload} onChange={e=>setWorkload(e.target.value)}><option value="">Any workload</option>{['READ_HEAVY','WRITE_HEAVY','MIXED'].map(x=><option key={x}>{x}</option>)}</select></label><label>Action<select value={action} onChange={e=>setAction(e.target.value)}><option value="">Any action</option>{['create_index','analyze_table','retry_with_backoff','cache_read_query'].map(x=><option key={x}>{x}</option>)}</select></label><button className="btn" onClick={()=>setMap(!map)}>{map?'List view':'Relationship view'}</button></div>
          {localFilters&&<p className="muted small">Filtering the current result page ({visible.length} matches). Change page to inspect more lessons.</p>}
          {map&&<div className="knowledge-map"><span className="map-node">Shared memory</span><span className="map-connector"/><div>{visible.map(x=><button key={x.record.lesson_id} type="button" className="btn map-lesson" onClick={()=>setSelection({lessonId:x.record.lesson_id,version:null})}>{x.record.draft.title}</button>)}</div></div>}
          <p className="muted small">
            Full-text search (FTS5/BM25) over titles, descriptions, claims, guidance and scope tags of each lesson's
            current version. Verified lessons are shown by default. Choose another status to inspect candidates or reviews.
          </p>
        </section>

        <div className={`explorer-layout ${selection ? "explorer-layout-split" : ""}`}>
          <section className="card explorer-list" aria-label="Lessons" aria-busy={results.loading}>
            <div className="section-title-row">
              <h3>{searching ? `Results for “${filters.q}”` : "Lessons"}</h3>
              {results.loading && results.data ? <span className="muted small">Updating…</span> : null}
            </div>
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
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Lesson</th>
                        <th>Status</th>
                        <th>Tier</th>
                        <th>Version</th>
                        {searching ? <th>Relevance</th> : <th>Updated</th>}
                      </tr>
                    </thead>
                    <tbody>
                      {visible.map((hit) => {
                        const active = selection?.lessonId === hit.record.lesson_id;
                        return (
                          <tr key={hit.record.lesson_id} className={active ? "explorer-row-active" : undefined}>
                            <td>
                              <button
                                type="button"
                                className="btn btn-link explorer-lesson-link"
                                aria-current={active ? "true" : undefined}
                                onClick={() => setSelection({ lessonId: hit.record.lesson_id, version: null })}
                              >
                                {hit.record.draft.title}
                              </button>
                              <div className="muted small mono">{hit.record.lesson_id}</div>
                            </td>
                            <td>
                              <StatusBadge value={hit.record.lifecycle_status} />
                            </td>
                            <td>
                              <Badge tone={tierTone(hit.memory_tier)}>{hit.memory_tier}</Badge>
                            </td>
                            <td>v{hit.record.version}</td>
                            <td className="small">
                              {searching ? formatScore(hit.score) : formatDateTime(hit.record.updated_at)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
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
            <LessonDetail
              key={selection.lessonId}
              api={api}
              lessonId={selection.lessonId}
              version={selection.version}
              onSelectVersion={(version) => setSelection({ lessonId: selection.lessonId, version })}
              onClose={() => setSelection(null)}
            />
          ) : null}
        </div>
    </MemoryShell>
  );
}
