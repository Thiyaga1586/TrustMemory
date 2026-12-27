import {LessonBoundary} from '../transfer/TransferAudit';
import { useEffect, useState } from "react";
import {request} from "../../api/client";
import { Badge, StatusBadge } from "../../components/shared/Badge";
import { JsonBlock } from "../../components/shared/JsonBlock";
import { Timeline } from "../../components/shared/Timeline";
import type { MemoryApi } from "./api";
import { EmptyState, Loading, OffsetPager, RemoteError } from "./ExplorerStates";
import {
  actionFields,
  formatDateTime,
  formatDays,
  freshnessTone,
  lifecycleSteps,
  percent,
  prependOlder,
  tierTone,
  trustTone,
  versionRange,
} from "./format";
import type { AuditEvent, LessonView, MemoryLessonRecord } from "./types";
import { useRemote } from "./useRemote";

const VERSION_PAGE = 10;
const LIFECYCLE_PAGE = 20;

export function LessonDetail({
  api,
  lessonId,
  version,
  onSelectVersion,
  onClose,
}: {
  api: MemoryApi;
  lessonId: string;
  version: number | null;
  onSelectVersion: (version: number | null) => void;
  onClose: () => void;
}) {
  const [section,setSection]=useState<'summary'|'evidence'|'history'>('summary');
  const [recheck,setRecheck]=useState(false);
  const [message,setMessage]=useState('');
  const [evidence,setEvidence]=useState<unknown>(null);
  const lesson = useRemote<LessonView>((signal) => api.lesson(lessonId, version, signal), [api, lessonId, version]);

  useEffect(()=>{const refresh=(event:Event)=>{if((event as CustomEvent).detail?.lessonId===lessonId)lesson.reload()};window.addEventListener('trustmemory:lesson-revoked',refresh);return()=>window.removeEventListener('trustmemory:lesson-revoked',refresh)},[lessonId,lesson.reload]);

  if (lesson.loading && !lesson.data) {
    return (
      <section className="card">
        <Loading label="Loading lesson…" />
      </section>
    );
  }
  if (lesson.error) {
    return (
      <section className="card">
        <RemoteError error={lesson.error} title="Could not load the lesson" />
        <div className="button-row">
          <button type="button" className="btn btn-small" onClick={lesson.reload}>
            Retry
          </button>
          {version !== null ? (
            <button type="button" className="btn btn-small" onClick={() => onSelectVersion(null)}>
              Show current version
            </button>
          ) : null}
          <button type="button" className="btn btn-small" onClick={onClose}>
            Close
          </button>
        </div>
      </section>
    );
  }
  if (!lesson.data) {
    return null;
  }
  const { record, memory_tier: tier } = lesson.data;
  const draft = record.draft;
  const viewingOldVersion = version !== null;

  return (
    <section className="explorer-detail" aria-label="Lesson details">
      <div className="card">
        <div className="section-title-row">
          <div>
            <div className="eyebrow mono">{record.lesson_id}</div>
            <h2 className="explorer-title">{draft.title}</h2>
          </div>
          <button type="button" className="btn btn-small" onClick={onClose} aria-label="Close lesson details">
            Close
          </button>
        </div>
        <div className="badge-row">
          <StatusBadge value={record.lifecycle_status} />
          <Badge tone={tierTone(tier)}>{tier}</Badge>
          <Badge tone="neutral">v{record.version}</Badge>
          {record.verification_id ? (
            <Badge tone="neutral" title="Applied verification report">
              verification {record.verification_id}
            </Badge>
          ) : (
            <Badge tone="warning">no applied verification</Badge>
          )}
        </div>
        {viewingOldVersion ? (
          <div className="banner banner-warning banner-compact">
            You are viewing version {record.version}, which may not be the current version.{" "}
            <button type="button" className="btn btn-link btn-small" onClick={() => onSelectVersion(null)}>
              Show current version
            </button>
          </div>
        ) : null}
        <p>{draft.description}</p><LessonBoundary lessonId={record.lesson_id} version={record.version}/><a className="text-link" href={`/?page=transfer&lesson=${encodeURIComponent(record.lesson_id)}`}>Inspect transfer decisions and lineage →</a>
        <div className="button-row">{record.lifecycle_status==='VERIFIED'&& !viewingOldVersion && <a className="pill-primary" href={`/?page=agents&agent=agent_beta&fixture=${encodeURIComponent(String(draft.action.fixture_id))}`}>Try a related task with Beta ↗</a>}
        <button className="btn" disabled={recheck || viewingOldVersion} onClick={async()=>{setRecheck(true);setMessage('');try{await request('/verification/reverify',{method:'POST',body:JSON.stringify({lesson_id:record.lesson_id,version:record.version,idempotency_key:`ui_${crypto.randomUUID()}`})});setMessage('Re-verification completed.');lesson.reload()}catch(e){setMessage(e instanceof Error?e.message:String(e))}finally{setRecheck(false)}}}>{recheck?'Testing…':'Re-verify'}</button>
        {record.verification_id&&<button className="btn" onClick={async()=>{try{setEvidence(await request(`/verification/${encodeURIComponent(record.verification_id!)}/evidence`))}catch(e){setMessage(e instanceof Error?e.message:String(e))}}}>View evidence</button>}</div>
        {message&&<p role="status">{message}</p>}{evidence!==null&&<JsonBlock value={evidence} summary="Independent verification evidence" open/>}
        <details className="json-details"><summary>Record metadata</summary><div className="kv-grid">
          <div className="kv">
            <span>Created</span>
            <span>{formatDateTime(record.created_at)}</span>
          </div>
          <div className="kv">
            <span>Updated</span>
            <span>{formatDateTime(record.updated_at)}</span>
          </div>
          <div className="kv">
            <span>Verification policy</span>
            <span className="mono small">{record.verification_policy_version ?? "—"}</span>
          </div>
        </div></details>
      </div>

      <nav className="memory-section-switch" aria-label="Lesson sections">{(['summary','evidence','history'] as const).map(item=><button key={item} type="button" aria-pressed={section===item} onClick={()=>setSection(item)}>{item === 'summary' ? 'Scope & trust' : item === 'evidence' ? 'Claims & sources' : 'History'}</button>)}</nav>
      {section==='summary'&&<>
      <ScopePanel record={record}/>
      <TrustPanel api={api} lessonId={record.lesson_id} version={record.version} />

      </>}
      {section==='evidence'&&<>
        <ClaimsPanel record={record}/>
        <ProvenancePanel record={record}/>
        <JsonBlock value={lesson.data} summary="Raw lesson record (JSON)" />
      </>}
      {section==='history'&&
      <div className="explorer-stack">
        <VersionHistory
          api={api}
          lessonId={record.lesson_id}
          shownVersion={record.version}
          onSelectVersion={onSelectVersion}
        />
        <LifecycleHistory api={api} lessonId={record.lesson_id} />
      </div>}
    </section>
  );
}

function TrustPanel({ api, lessonId, version }: { api: MemoryApi; lessonId: string; version: number }) {
  const trust = useRemote((signal) => api.trust(lessonId, version, signal), [api, lessonId, version]);
  return (
    <div className="card" aria-label="Trust and freshness">
      <div className="section-title-row">
        <h3>Trust &amp; freshness</h3>
        {trust.data ? <span className="muted small mono">{trust.data.policy_version}</span> : null}
      </div>
      {trust.loading && !trust.data ? <Loading label="Assessing trust…" /> : null}
      {trust.error ? <RemoteError error={trust.error} title="Trust assessment unavailable" onRetry={trust.reload} /> : null}
      {trust.data ? (
        <>
          <div className="badge-row">
            <Badge tone={trustTone(trust.data.trust_level)}>trust: {trust.data.trust_level}</Badge>
            <Badge tone={freshnessTone(trust.data.freshness_level)}>freshness: {trust.data.freshness_level}</Badge>
            {trust.data.simulated_verification ? (
              <Badge tone="fake" title="Verified by the simulated (FAKE) verifier: not live evidence.">
                simulated verification
              </Badge>
            ) : null}
          </div>
          {trust.data.trust_level === "LOW" || trust.data.trust_level === "UNTRUSTED" ? (
            <div className="banner banner-warning banner-compact">
              Low trust: treat this lesson as unproven until it gains verification or successful outcomes.
            </div>
          ) : null}
          {trust.data.freshness_level === "STALE" ? (
            <div className="banner banner-warning banner-compact">
              Stale evidence: the newest evidence is {formatDays(trust.data.evidence_age_days)} old.
            </div>
          ) : null}
          <div className="meta-grid spaced-top">
            <div>
              <span className="meta-label">Trust score</span>
              <span>{percent(trust.data.trust_score)}</span>
            </div>
            <div>
              <span className="meta-label">Effective (× freshness)</span>
              <span>{percent(trust.data.effective_score)}</span>
            </div>
            <div>
              <span className="meta-label">Freshness</span>
              <span>
                {percent(trust.data.freshness)} · from {trust.data.freshness_anchor.toLowerCase()}
              </span>
            </div>
            <div>
              <span className="meta-label">Evidence age</span>
              <span>{formatDays(trust.data.evidence_age_days)}</span>
            </div>
            <div>
              <span className="meta-label">Verification</span>
              <span>{percent(trust.data.components.verification)}</span>
            </div>
            <div>
              <span className="meta-label">Provenance</span>
              <span>{percent(trust.data.components.provenance)}</span>
            </div>
            <div>
              <span className="meta-label">Outcomes</span>
              <span>
                {percent(trust.data.components.outcome)} ·{" "}
                {Object.entries(trust.data.outcomes.counts)
                  .map(([kind, n]) => `${n} ${kind.toLowerCase()}`)
                  .join(", ") || "none"}
              </span>
            </div>
            <div>
              <span className="meta-label">Lifecycle cap</span>
              <span>{percent(trust.data.components.lifecycle_cap)}</span>
            </div>
          </div>
          {trust.data.missing_evidence.length > 0 ? (
            <>
              <h4 className="spaced-top">Missing evidence</h4>
              <ul className="tight-list">
                {trust.data.missing_evidence.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </>
          ) : null}
          {trust.data.reasons.length > 0 ? (
            <details className="json-details">
              <summary>Why this score ({trust.data.reasons.length})</summary>
              <ul className="tight-list">
                {trust.data.reasons.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </details>
          ) : null}
        </>
      ) : null}
    </div>
  );
}

function ScopePanel({ record }: { record: MemoryLessonRecord }) {
  const { scope, action } = record.draft;
  return (
    <div className="card">
      <h3>Scope &amp; action</h3>
      <div className="kv">
        <span>Fault type</span>
        <span>{scope.fault_type}</span>
      </div>
      <div className="kv">
        <span>Engine</span>
        <span>
          {scope.database_engine} ({versionRange(scope)})
        </span>
      </div>
      <div className="kv">
        <span>Workload / size</span>
        <span>
          {scope.workload_profile} · {scope.table_size_band}
        </span>
      </div>
      <div className="kv">
        <span>Query pattern</span>
        <span className="mono small">{scope.query_pattern}</span>
      </div>
      <div className="kv">
        <span>Action</span>
        <span className="mono">{action.action_id}</span>
      </div>
      {actionFields(action).map(([key, value]) => (
        <div className="kv" key={key}>
          <span>{key}</span>
          <span className="mono small">{value}</span>
        </div>
      ))}
      <ListBlock title="Expected effects" items={record.draft.expected_effects} />
      <ListBlock title="Preconditions" items={record.draft.preconditions} />
      <ListBlock title="Required conditions" items={scope.required_conditions} />
      <ListBlock title="Avoid when" items={[...record.draft.avoid_when, ...scope.avoid_conditions]} />
    </div>
  );
}

function ListBlock({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) {
    return null;
  }
  return (
    <>
      <h4 className="spaced-top">{title}</h4>
      <ul className="tight-list">
        {items.map((item, index) => (
          <li key={`${index}-${item}`}>{item}</li>
        ))}
      </ul>
    </>
  );
}

function ProvenancePanel({ record }: { record: MemoryLessonRecord }) {
  const p = record.draft.provenance;
  const rows: Array<[string, string]> = [
    ["Source type", p.source_type],
    ["Source agent", p.source_agent_id],
    ["Source run", p.source_run_id],
    ["Source task", p.source_task_id],
    ["Provider / model", `${p.provider} / ${p.model_id}`],
    ["Prompt version", p.prompt_version],
    ["Execution trace", p.execution_trace_reference],
    ["Recorded", formatDateTime(p.created_at)],
  ];
  return (
    <div className="card">
      <h3>Provenance</h3>
      <p className="muted small">Where this lesson came from. Provenance points to evidence; it is not evidence itself.</p>
      {rows.map(([label, value]) => (
        <div className="kv" key={label}>
          <span>{label}</span>
          <span className="mono small">{value}</span>
        </div>
      ))}
      <h4 className="spaced-top">Source reference</h4>
      <div className="excerpt">{p.source_reference}</div>
      <h4 className="spaced-top">Reference evidence</h4>
      {record.draft.reference_evidence.length === 0 ? (
        <p className="muted small">No curated reference evidence.</p>
      ) : (
        <ul className="tight-list">
          {record.draft.reference_evidence.map((item) => (
            <li key={item.evidence_id}>
              <span className="mono small">{item.evidence_type}</span> {item.description}{" "}
              <span className="muted small">({item.reference})</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ClaimsPanel({ record }: { record: MemoryLessonRecord }) {
  return (
    <div className="card">
      <h3>Claims ({record.draft.claims.length})</h3>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Claim</th>
              <th>Type</th>
              <th>Criticality</th>
              <th>Statement</th>
              <th>Expected observation</th>
            </tr>
          </thead>
          <tbody>
            {record.draft.claims.map((claim) => (
              <tr key={claim.claim_id}>
                <td className="mono small">{claim.claim_id}</td>
                <td className="small">{claim.claim_type}</td>
                <td>
                  <Badge tone={claim.criticality === "CRITICAL" ? "danger" : claim.criticality === "IMPORTANT" ? "warning" : "neutral"}>
                    {claim.criticality}
                  </Badge>
                </td>
                <td>{claim.statement}</td>
                <td className="small">{claim.expected_observation}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function VersionHistory({
  api,
  lessonId,
  shownVersion,
  onSelectVersion,
}: {
  api: MemoryApi;
  lessonId: string;
  shownVersion: number;
  onSelectVersion: (version: number | null) => void;
}) {
  const [offset, setOffset] = useState(0);
  useEffect(() => setOffset(0), [lessonId]);
  const history = useRemote((signal) => api.versions(lessonId, VERSION_PAGE, offset, signal), [api, lessonId, offset]);
  return (
    <div className="card">
      <div className="section-title-row">
        <h3>Version history</h3>
        {history.data ? <span className="muted small">{history.data.total} total</span> : null}
      </div>
      {history.loading && !history.data ? <Loading label="Loading versions…" /> : null}
      {history.error ? <RemoteError error={history.error} title="Could not load versions" onRetry={history.reload} /> : null}
      {history.data && history.data.versions.length === 0 ? <EmptyState>No versions on this page.</EmptyState> : null}
      {history.data && history.data.versions.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Version</th>
                  <th>Status</th>
                  <th>Title</th>
                  <th>Created</th>
                </tr>
              </thead>
              <tbody>
                {history.data.versions.map((item) => (
                  <tr key={item.version} className={item.version === shownVersion ? "explorer-row-active" : undefined}>
                    <td>
                      <button
                        type="button"
                        className="btn btn-link btn-small"
                        aria-current={item.version === shownVersion ? "true" : undefined}
                        onClick={() => onSelectVersion(item.version)}
                      >
                        v{item.version}
                      </button>
                    </td>
                    <td>
                      <StatusBadge value={item.lifecycle_status} />
                    </td>
                    <td className="small">{item.draft.title}</td>
                    <td className="small">{formatDateTime(item.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <OffsetPager
            label="Version history pages"
            offset={history.data.offset}
            limit={history.data.limit}
            count={history.data.count}
            hasMore={history.data.has_more}
            nextOffset={history.data.next_offset}
            loading={history.loading}
            onChange={setOffset}
          />
        </>
      ) : null}
    </div>
  );
}

function LifecycleHistory({ api, lessonId }: { api: MemoryApi; lessonId: string }) {
  // Newest page first; "Load older" walks back with before_seq (keyset pagination).
  const latest = useRemote((signal) => api.lifecycle(lessonId, LIFECYCLE_PAGE, null, signal), [api, lessonId]);
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [olderCursor, setOlderCursor] = useState<number | null>(null);
  const [olderLoading, setOlderLoading] = useState(false);
  const [olderError, setOlderError] = useState<Error | null>(null);

  useEffect(() => {
    setEvents(latest.data?.events ?? []);
    setOlderCursor(latest.data?.has_more ? latest.data.next_before_seq : null);
    setOlderError(null);
  }, [latest.data]);

  async function loadOlder() {
    if (olderCursor === null) {
      return;
    }
    setOlderLoading(true);
    setOlderError(null);
    try {
      const page = await api.lifecycle(lessonId, LIFECYCLE_PAGE, olderCursor);
      setEvents((current) => prependOlder(current, page.events));
      setOlderCursor(page.has_more ? page.next_before_seq : null);
    } catch (err) {
      setOlderError(err instanceof Error ? err : new Error("Could not load older transitions."));
    } finally {
      setOlderLoading(false);
    }
  }

  return (
    <div className="card">
      <h3>Lifecycle</h3>
      <p className="muted small">Status changes recorded by collective memory, oldest first.</p>
      {latest.loading && !latest.data ? <Loading label="Loading lifecycle history…" /> : null}
      {latest.error ? <RemoteError error={latest.error} title="Could not load lifecycle history" onRetry={latest.reload} /> : null}
      {latest.data ? (
        <>
          {olderCursor !== null ? (
            <div className="button-row">
              <button type="button" className="btn btn-small" disabled={olderLoading} onClick={() => void loadOlder()}>
                {olderLoading ? "Loading…" : "Load older transitions"}
              </button>
            </div>
          ) : null}
          {olderError ? <RemoteError error={olderError} title="Could not load older transitions" /> : null}
          <Timeline steps={lifecycleSteps(events)} emptyLabel="No lifecycle transitions yet: the lesson is still a candidate." />
        </>
      ) : null}
    </div>
  );
}
