import { useEffect, useMemo, useRef, useState } from "react";
import { Badge } from "../../../components/shared/Badge";
import { ApiKeyPanel } from "../ApiKeyPanel";
import { apiKeyStore, isAuthError, memoryApi } from "../api";
import { EmptyState, Loading, OffsetPager, RemoteError } from "../ExplorerStates";
import { formatDateTime } from "../format";
import { MemoryShell } from "../MemoryShell";
import { useRemote } from "../useRemote";
import "../memory-polish.css";
import { ConflictDetail } from "./ConflictDetail";
import { conflictHash, conflictStatusTone, humanize, parseConflictSelection, severityTone } from "./conflictFormat";
import { CONFLICT_SEVERITIES, CONFLICT_STATUSES, CONFLICT_TYPES } from "./types";
import type { ConflictSeverity, ConflictStatus, ConflictType } from "./types";

const PAGE_SIZES = [10, 25, 50, 100];

interface Filters {
  status: ConflictStatus | "";
  conflictType: ConflictType | "";
  severity: ConflictSeverity | "";
  currentOnly: boolean;
  limit: number;
}

// Reviewers usually work the open queue; "Any status" shows history too.
const DEFAULT_FILTERS: Filters = { status: "OPEN", conflictType: "", severity: "", currentOnly: false, limit: 25 };

export function ConflictReview() {
  const [apiKey, setApiKey] = useState(() => apiKeyStore.get());
  const api = useMemo(() => memoryApi(apiKey), [apiKey]);
  const [search,setSearch]=useState('');
  const [filters, setFilters] = useState<Filters>(DEFAULT_FILTERS);
  const [offset, setOffset] = useState(0);
  const [listVersion, setListVersion] = useState(0);
  const [selected, setSelected] = useState<string | null>(() => parseConflictSelection(window.location.hash));
  const detailRef = useRef<HTMLDivElement>(null);
  function selectConflict(id:string) {
    setSelected(id);
    if(window.matchMedia("(max-width:900px)").matches) requestAnimationFrame(()=>detailRef.current?.scrollIntoView({block:"start"}));
  }

  useEffect(() => {
    const hash = conflictHash(selected);
    if (hash !== window.location.hash) {
      window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}${hash}`);
    }
  }, [selected]);
  useEffect(() => {
    const onHash = () => setSelected(parseConflictSelection(window.location.hash));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const hasKey = Boolean(apiKey);
  const identity = useRemote((signal) => api.whoami(signal), [api], hasKey);
  const list = useRemote(
    (signal) =>
      api.conflicts(
        {
          status: filters.status,
          conflictType: filters.conflictType,
          severity: filters.severity,
          currentOnly: filters.currentOnly,
          limit: filters.limit,
          offset,
        },
        signal,
      ),
    [api, filters, offset, listVersion],
    hasKey,
  );

  function apply(next: Filters) {
    setFilters(next);
    setOffset(0);
  }

  const visible = list.data?.conflicts.filter(c=>!search.trim()||`${c.description} ${c.conflict_type} ${c.conflict_id}`.toLowerCase().includes(search.trim().toLowerCase())) ?? [];
  const needsKey = !hasKey || isAuthError(identity.error) || isAuthError(list.error);
  const filtered = filters.status !== "" || filters.conflictType !== "" || filters.severity !== "" || filters.currentOnly;

  return (
    <MemoryShell
      title="Conflict Review"
      current="conflicts"
      status={
        identity.data ? (
          <>
            <Badge tone={identity.data.permissions.review_conflicts ? "success" : "neutral"}>
              {identity.data.permissions.review_conflicts ? "reviewer" : "read only"}
            </Badge>
            <span className="small mono explorer-header-meta" title={`Roles: ${identity.data.roles.join(", ")}`}>
              {identity.data.principal_id}
            </span>
            {identity.data.auth_mode === "disabled" ? <Badge tone="fake">auth disabled</Badge> : null}
          </>
        ) : (
          <span className="muted small">{identity.loading ? "Checking identity…" : "Not signed in"}</span>
        )
      }
      footer="Conflict decisions are recorded with the authenticated reviewer and never change a lesson's lifecycle status by themselves."
    >
      {needsKey && <details className="memory-access" open><summary>API access settings</summary><ApiKeyPanel
        apiKey={apiKey}
        highlight={needsKey}
        hint="Reviewing needs a key whose principal has the conflict_reviewer role; any key can read conflicts. Your decisions are recorded under that principal."
        onSave={(value) => {
          apiKeyStore.set(value);
          setApiKey(value);
        }}
      /></details>}

      <section className="card memory-filters" aria-label="Filter conflicts">
        <label className="memory-search">Search current page<input value={search} onChange={e=>setSearch(e.target.value)} placeholder="Conflict or description"/></label>
        <div className="controls-row">
          <label>
            Status
            <select value={filters.status} onChange={(e) => apply({ ...filters, status: e.target.value as Filters["status"] })}>
              <option value="">Any status</option>
              {CONFLICT_STATUSES.map((value) => (
                <option key={value} value={value}>
                  {humanize(value)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Type
            <select
              value={filters.conflictType}
              onChange={(e) => apply({ ...filters, conflictType: e.target.value as Filters["conflictType"] })}
            >
              <option value="">Any type</option>
              {CONFLICT_TYPES.map((value) => (
                <option key={value} value={value}>
                  {humanize(value)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Severity
            <select value={filters.severity} onChange={(e) => apply({ ...filters, severity: e.target.value as Filters["severity"] })}>
              <option value="">Any severity</option>
              {CONFLICT_SEVERITIES.map((value) => (
                <option key={value} value={value}>
                  {humanize(value)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Page size
            <select value={filters.limit} onChange={(e) => apply({ ...filters, limit: Number(e.target.value) })}>
              {PAGE_SIZES.map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </label>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={filters.currentOnly}
              onChange={(e) => apply({ ...filters, currentOnly: e.target.checked })}
            />
            Current lesson versions only
          </label>
          <div className="button-row">
            <button type="button" className="btn" onClick={() => {apply(DEFAULT_FILTERS); setSearch('');}}>
              Reset
            </button>
            <button type="button" className="btn" onClick={list.reload} disabled={list.loading}>
              Refresh
            </button>
          </div>
        </div>
      </section>

      <div className={`explorer-layout memory-workspace conflict-workspace ${selected ? "explorer-layout-split" : ""}`}>
        <section className="card explorer-list" aria-label="Conflicts" aria-busy={list.loading}>
          <div className="section-title-row">
            <h3>{filters.status ? `${humanize(filters.status)} conflicts` : "Conflicts"}</h3>
            {list.loading && list.data ? <span className="muted small">Updating…</span> : null}
          </div>
          {!hasKey ? (
            <EmptyState>
              <p>Persisted conflict review requires an evaluator API key in API access settings above.</p>
              <p><a className="text-link" href="/?page=agents">Run an isolated live Groq experiment without credentials →</a></p>
            </EmptyState>
          ) : null}
          {list.loading && !list.data ? <Loading label="Loading conflicts…" /> : null}
          {list.error ? <RemoteError error={list.error} title="Could not load conflicts" onRetry={list.reload} /> : null}
          {list.data && visible.length === 0 ? (
            <EmptyState>
              {offset > 0
                ? "No more conflicts on this page."
                : filtered
                  ? "No conflicts match these filters. Nothing to review here."
                  : "No conflicts have been detected."}
            </EmptyState>
          ) : null}
          {list.data && visible.length > 0 ? (
            <ul className="memory-result-list" aria-label="Conflicts on this page">
              {visible.map(conflict => {
                const active = conflict.conflict_id === selected;
                return <li key={conflict.conflict_id} className={active ? "memory-result-active" : undefined}>
                  <button type="button" className="memory-result" aria-pressed={active} aria-controls="selected-conflict" onClick={()=>selectConflict(conflict.conflict_id)}>
                    <span className="memory-result-icon conflict-icon" aria-hidden="true">◇</span>
                    <span className="memory-result-main"><strong>{humanize(conflict.conflict_type)}</strong><span className="memory-result-description">{conflict.description}</span><span className="memory-result-meta">{conflict.affected_versions.length} affected version(s) · {formatDateTime(conflict.detected_at)}{!conflict.is_current && ' · Superseded version'}</span></span>
                    <span className="memory-result-end"><Badge tone={severityTone(conflict.severity)}>{conflict.severity}</Badge><Badge tone={conflictStatusTone(conflict.status)}>{humanize(conflict.status)}</Badge></span>
                  </button>
                </li>;
              })}
            </ul>
          ) : null}
          {list.data && (list.data.count > 0 || offset > 0) ? (
            <OffsetPager
              label="Conflict pages"
              offset={list.data.offset}
              limit={list.data.limit}
              count={list.data.count}
              hasMore={list.data.has_more}
              nextOffset={list.data.next_offset}
              loading={list.loading}
              onChange={setOffset}
            />
          ) : null}
        </section>

        {selected ? (
          <div id="selected-conflict" ref={detailRef} className="memory-inspector"><ConflictDetail
            key={selected}
            api={api}
            conflictId={selected}
            identity={identity.data}
            onChanged={() => setListVersion((value) => value + 1)}
            onClose={() => setSelected(null)}
          /></div>
        ) : null}
      </div>
    </MemoryShell>
  );
}
