import { useEffect, useMemo, useState } from "react";
import { Badge } from "../../../components/shared/Badge";
import { ApiKeyPanel } from "../ApiKeyPanel";
import { apiKeyStore, isAuthError, memoryApi } from "../api";
import { EmptyState, Loading, OffsetPager, RemoteError } from "../ExplorerStates";
import { formatDateTime } from "../format";
import { MemoryShell } from "../MemoryShell";
import { useRemote } from "../useRemote";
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

  const identity = useRemote((signal) => api.whoami(signal), [api]);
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
  );

  function apply(next: Filters) {
    setFilters(next);
    setOffset(0);
  }

  const needsKey = isAuthError(identity.error) || isAuthError(list.error);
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
      <ApiKeyPanel
        apiKey={apiKey}
        highlight={needsKey}
        hint="Reviewing needs a key whose principal has the conflict_reviewer role; any key can read conflicts. Your decisions are recorded under that principal."
        onSave={(value) => {
          apiKeyStore.set(value);
          setApiKey(value);
        }}
      />

      <section className="card" aria-label="Filter conflicts">
        <label>Search current page<input value={search} onChange={e=>setSearch(e.target.value)} placeholder="Conflict or description"/></label>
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
            <button type="button" className="btn" onClick={() => apply(DEFAULT_FILTERS)}>
              Reset
            </button>
            <button type="button" className="btn" onClick={list.reload} disabled={list.loading}>
              Refresh
            </button>
          </div>
        </div>
      </section>

      <div className={`explorer-layout ${selected ? "explorer-layout-split" : ""}`}>
        <section className="card explorer-list" aria-label="Conflicts" aria-busy={list.loading}>
          <div className="section-title-row">
            <h3>{filters.status ? `${humanize(filters.status)} conflicts` : "Conflicts"}</h3>
            {list.loading && list.data ? <span className="muted small">Updating…</span> : null}
          </div>
          {list.loading && !list.data ? <Loading label="Loading conflicts…" /> : null}
          {list.error ? <RemoteError error={list.error} title="Could not load conflicts" onRetry={list.reload} /> : null}
          {list.data && list.data.count === 0 ? (
            <EmptyState>
              {offset > 0
                ? "No more conflicts on this page."
                : filtered
                  ? "No conflicts match these filters. Nothing to review here."
                  : "No conflicts have been detected."}
            </EmptyState>
          ) : null}
          {list.data && list.data.count > 0 ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Conflict</th>
                    <th>Severity</th>
                    <th>Status</th>
                    <th>Lessons</th>
                    <th>Detected</th>
                  </tr>
                </thead>
                <tbody>
                  {list.data.conflicts.filter(c=>!search||`${c.description} ${c.conflict_type} ${c.conflict_id}`.toLowerCase().includes(search.toLowerCase())).map((conflict) => {
                    const active = conflict.conflict_id === selected;
                    return (
                      <tr key={conflict.conflict_id} className={active ? "explorer-row-active" : undefined}>
                        <td>
                          <button
                            type="button"
                            className="btn btn-link explorer-lesson-link"
                            aria-current={active ? "true" : undefined}
                            onClick={() => setSelected(conflict.conflict_id)}
                          >
                            {humanize(conflict.conflict_type)}
                          </button>
                          <div className="muted small">{conflict.description}</div>
                          {conflict.is_current ? null : <Badge tone="warning">superseded version</Badge>}
                        </td>
                        <td>
                          <Badge tone={severityTone(conflict.severity)}>{conflict.severity}</Badge>
                        </td>
                        <td>
                          <Badge tone={conflictStatusTone(conflict.status)}>{conflict.status}</Badge>
                        </td>
                        <td className="mono small">
                          {conflict.affected_versions.map((v) => (
                            <div key={`${v.lesson_id}-${v.version}`}>
                              {v.lesson_id} v{v.version}
                            </div>
                          ))}
                        </td>
                        <td className="small">{formatDateTime(conflict.detected_at)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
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
          <ConflictDetail
            key={selected}
            api={api}
            conflictId={selected}
            identity={identity.data}
            onChanged={() => setListVersion((value) => value + 1)}
            onClose={() => setSelected(null)}
          />
        ) : null}
      </div>
    </MemoryShell>
  );
}
