import { useEffect, useState } from "react";
import { Badge, StatusBadge } from "../../../components/shared/Badge";
import { JsonBlock } from "../../../components/shared/JsonBlock";
import { Timeline } from "../../../components/shared/Timeline";
import type { MemoryApi } from "../api";
import { Loading, RemoteError } from "../ExplorerStates";
import { formatDateTime, percent, prependOlder, tierTone } from "../format";
import type { AuditEvent } from "../types";
import { useRemote } from "../useRemote";
import { ConflictActions } from "./ConflictActions";
import {
  conflictSides,
  conflictStatusTone,
  humanize,
  parseEvidence,
  recordRows,
  severityTone,
} from "./conflictFormat";
import type { ConflictSide, ParsedEvidence } from "./conflictFormat";
import type { ConflictView, Whoami } from "./types";

const HISTORY_PAGE = 20;

export function ConflictDetail({
  api,
  conflictId,
  identity,
  onChanged,
  onClose,
}: {
  api: MemoryApi;
  conflictId: string;
  identity: Whoami | null;
  onChanged: (updated: ConflictView) => void;
  onClose: () => void;
}) {
  const remote = useRemote((signal) => api.conflict(conflictId, signal), [api, conflictId]);
  // After an action the server's response is shown immediately (no refetch needed).
  const [latest, setLatest] = useState<ConflictView | null>(null);
  const [historyVersion, setHistoryVersion] = useState(0);
  const [section,setSection]=useState<"compare"|"evidence"|"history">("compare");
  useEffect(() => setLatest(null), [remote.data]);
  const conflict = latest ?? remote.data;

  if (remote.loading && !conflict) {
    return (
      <section className="card">
        <Loading label="Loading conflict…" />
      </section>
    );
  }
  if (remote.error) {
    return (
      <section className="card">
        <RemoteError error={remote.error} title="Could not load the conflict" />
        <div className="button-row">
          <button type="button" className="btn btn-small" onClick={remote.reload}>
            Retry
          </button>
          <button type="button" className="btn btn-small" onClick={onClose}>
            Close
          </button>
        </div>
      </section>
    );
  }
  if (!conflict) {
    return null;
  }
  const evidence = parseEvidence(conflict.evidence);
  const closed = conflict.status === "RESOLVED" || conflict.status === "DISMISSED";

  return (
    <section className="explorer-detail" aria-label="Conflict details">
      <div className="card">
        <div className="section-title-row">
          <div>
            <div className="eyebrow mono">{conflict.conflict_id}</div>
            <h2 className="explorer-title">{humanize(conflict.conflict_type)}</h2>
          </div>
          <button type="button" className="btn btn-small" onClick={onClose} aria-label="Close conflict details">
            Close
          </button>
        </div>
        <div className="badge-row">
          <Badge tone={severityTone(conflict.severity)}>severity: {conflict.severity}</Badge>
          <Badge tone={conflictStatusTone(conflict.status)}>{conflict.status}</Badge>
          {conflict.is_current ? null : (
            <Badge tone="warning" title="A newer version of an affected lesson exists">
              superseded version
            </Badge>
          )}
        </div>
        <p>{conflict.description}</p>
        {conflict.is_current ? null : (
          <div className="banner banner-warning banner-compact">
            At least one lesson in this conflict has a newer version. The conflict concerns the versions shown below;
            consider whether it still applies before deciding.
          </div>
        )}
        <div className="kv-grid">
          <div className="kv">
            <span>Detected</span>
            <span>
              {formatDateTime(conflict.detected_at)} by <span className="mono small">{conflict.detected_by}</span>
            </span>
          </div>
          <div className="kv">
            <span>Last change</span>
            <span>{formatDateTime(conflict.updated_at)}</span>
          </div>
        </div>
        {closed ? (
          <div className="conflict-decision">
            <h4>Decision</h4>
            <div className="kv">
              <span>Resolution</span>
              <span>{humanize(conflict.resolution)}</span>
            </div>
            <div className="kv">
              <span>Reviewer</span>
              <span className="mono small">{conflict.resolved_by ?? "—"}</span>
            </div>
            <div className="kv">
              <span>Decided</span>
              <span>{formatDateTime(conflict.resolved_at)}</span>
            </div>
            <div className="excerpt spaced-top">{conflict.resolution_notes}</div>
          </div>
        ) : null}
        <h4 className="spaced-top">Review</h4>
        <ConflictActions
          api={api}
          conflict={conflict}
          identity={identity}
          onChanged={(updated) => {
            setLatest(updated);
            setHistoryVersion((value) => value + 1);
            onChanged(updated);
          }}
          onStale={() => {
            setLatest(null);
            remote.reload();
            setHistoryVersion((value) => value + 1);
          }}
        />
      </div>

      <nav className="memory-section-switch" aria-label="Conflict sections">
        {(["compare", "evidence", "history"] as const).map(item=><button key={item} type="button" aria-pressed={section===item} onClick={()=>setSection(item)}>{item==='compare'?'Compare lessons':item==='evidence'?'Evidence':'Audit history'}</button>)}
      </nav>
      {section==='compare'&&<>
      <div className={conflictSides(conflict).length > 1 ? "grid-two explorer-grid" : undefined}>
        {conflictSides(conflict).map((side) => (
          <LessonVersionPanel key={side.role} api={api} side={side} evidence={evidence} />
        ))}
      </div><EvidencePanel evidence={evidence}/></>}
      {section==='evidence'&&<><EvidencePanel evidence={evidence}/><JsonBlock value={conflict} summary="Raw conflict record (JSON)"/></>}
      {section==='history' && identity?.permissions.read_conflict_history ? (
        <ConflictHistory key={historyVersion} api={api} conflictId={conflict.conflict_id} />
      ) : null}

      {section==='history' && !identity?.permissions.read_conflict_history && <p className="muted">Audit history requires read permission.</p>}
    </section>
  );
}

function EvidencePanel({ evidence }: { evidence: ParsedEvidence }) {
  const hasOther = Object.keys(evidence.other).length > 0;
  return (
    <div className="card" aria-label="Contradictory evidence">
      <h3>Evidence</h3>
      <p className="muted small">What the rule-based detector found. Statements are quoted from the stored lessons.</p>

      {evidence.claimPairs.length > 0 ? (
        <>
          <h4 className="spaced-top">Contradictory claims ({evidence.claimPairs.length})</h4>
          {evidence.claimPairs.map((pair, index) => (
            <div className="conflict-pair" key={`${pair.claimId}-${pair.otherClaimId}-${index}`}>
              <div className="conflict-pair-side">
                <div className="meta-label">
                  Primary · <span className="mono">{pair.claimId}</span> {pair.criticality[0] ? `· ${pair.criticality[0]}` : ""}
                </div>
                <div className="excerpt">{pair.statement}</div>
              </div>
              <div className="conflict-pair-side">
                <div className="meta-label">
                  Other · <span className="mono">{pair.otherClaimId}</span> {pair.criticality[1] ? `· ${pair.criticality[1]}` : ""}
                </div>
                <div className="excerpt">{pair.otherStatement}</div>
              </div>
              <div className="badge-row conflict-pair-meta">
                <Badge tone="neutral">{humanize(pair.claimType)}</Badge>
                {pair.axes.map((axis) => (
                  <Badge key={axis} tone="danger">
                    opposite {axis}
                  </Badge>
                ))}
                <span className="muted small">subject overlap {percent(pair.similarity)}</span>
              </div>
            </div>
          ))}
        </>
      ) : null}

      {evidence.effectPairs.length > 0 ? (
        <>
          <h4 className="spaced-top">Opposite expected effects ({evidence.effectPairs.length})</h4>
          {evidence.effectPairs.map((pair, index) => (
            <div className="conflict-pair" key={`${index}-${pair.effect}`}>
              <div className="conflict-pair-side">
                <div className="meta-label">Primary</div>
                <div className="excerpt">{pair.effect}</div>
              </div>
              <div className="conflict-pair-side">
                <div className="meta-label">Other</div>
                <div className="excerpt">{pair.otherEffect}</div>
              </div>
              <div className="badge-row conflict-pair-meta">
                {pair.axes.map((axis) => (
                  <Badge key={axis} tone="danger">
                    opposite {axis}
                  </Badge>
                ))}
                <span className="muted small">subject overlap {percent(pair.similarity)}</span>
              </div>
            </div>
          ))}
        </>
      ) : null}

      {evidence.contentSimilarity !== null ? (
        <p className="spaced-top">
          Content overlap: <strong>{percent(evidence.contentSimilarity)}</strong> (title, description and claims).
        </p>
      ) : null}

      {evidence.verifiedLesson || evidence.contradictedLesson ? (
        <div className="grid-two explorer-grid spaced-top">
          <RowsBlock title="Verified lesson" rows={recordRows(evidence.verifiedLesson)} />
          <RowsBlock title="Lesson whose verification contradicted it" rows={recordRows(evidence.contradictedLesson)} />
        </div>
      ) : null}

      {evidence.outcomeCounts ? (
        <>
          <h4 className="spaced-top">Reported outcomes</h4>
          <div className="badge-row">
            {Object.entries(evidence.outcomeCounts).map(([kind, count]) => (
              <Badge key={kind} tone={kind === "FAILURE" ? "danger" : kind === "SUCCESS" || kind === "IMPROVED" ? "success" : "neutral"}>
                {count} {kind.toLowerCase()}
              </Badge>
            ))}
          </div>
          {evidence.failureFeedbackIds.length > 0 ? (
            <p className="muted small">
              Failure feedback: <span className="mono">{evidence.failureFeedbackIds.join(", ")}</span>
            </p>
          ) : null}
        </>
      ) : null}

      {evidence.action || evidence.scope ? (
        <div className="grid-two explorer-grid spaced-top">
          {evidence.action ? <RowsBlock title="Action target" rows={recordRows(evidence.action)} /> : null}
          {evidence.scope ? <RowsBlock title="Overlapping scope" rows={recordRows(evidence.scope)} /> : null}
        </div>
      ) : null}

      {hasOther ? <JsonBlock value={evidence.other} summary="Other evidence (JSON)" /> : null}
    </div>
  );
}

function RowsBlock({ title, rows }: { title: string; rows: Array<[string, string]> }) {
  return (
    <div>
      <h4>{title}</h4>
      {rows.length === 0 ? <p className="muted small">—</p> : null}
      {rows.map(([label, value]) => (
        <div className="kv" key={label}>
          <span>{label}</span>
          <span className="mono small">{value}</span>
        </div>
      ))}
    </div>
  );
}

function LessonVersionPanel({ api, side, evidence }: { api: MemoryApi; side: ConflictSide; evidence: ParsedEvidence }) {
  const lesson = useRemote(
    (signal) => api.lesson(side.lessonId, side.version, signal),
    [api, side.lessonId, side.version],
  );
  // Claims named in the evidence are highlighted on the side they belong to.
  const flagged = new Set(
    evidence.claimPairs.map((pair) => (side.role === "primary" ? pair.claimId : pair.otherClaimId)),
  );
  return (
    <div className="card" aria-label={`${side.role} lesson version`}>
      <div className="section-title-row">
        <h3>{side.role === "primary" ? "Primary lesson" : "Other lesson"}</h3>
        <a
          className="btn btn-link btn-small"
          href={`/knowledge.html#lesson=${encodeURIComponent(side.lessonId)}&v=${side.version}`}
          target="_blank"
          rel="noreferrer"
        >
          Open in Knowledge Explorer
        </a>
      </div>
      <div className="eyebrow mono">
        {side.lessonId} · v{side.version}
      </div>
      {lesson.loading && !lesson.data ? <Loading label="Loading lesson version…" /> : null}
      {lesson.error ? <RemoteError error={lesson.error} title="Could not load this lesson version" onRetry={lesson.reload} /> : null}
      {lesson.data ? (
        <>
          <h4 className="spaced-top">{lesson.data.record.draft.title}</h4>
          <div className="badge-row">
            <StatusBadge value={lesson.data.record.lifecycle_status} />
            <Badge tone={tierTone(lesson.data.memory_tier)}>{lesson.data.memory_tier}</Badge>
            <Badge tone="neutral">v{lesson.data.record.version}</Badge>
          </div>
          <p className="small">{lesson.data.record.draft.description}</p>
          <div className="kv">
            <span>Scope</span>
            <span className="small">
              {lesson.data.record.draft.scope.database_engine} · {lesson.data.record.draft.scope.workload_profile} ·{" "}
              {lesson.data.record.draft.scope.table_size_band}
            </span>
          </div>
          <div className="kv">
            <span>Source</span>
            <span className="mono small">
              {lesson.data.record.draft.provenance.source_agent_id} / {lesson.data.record.draft.provenance.source_run_id}
            </span>
          </div>
          <h4 className="spaced-top">Claims</h4>
          <ul className="tight-list conflict-claims">
            {lesson.data.record.draft.claims.map((claim) => (
              <li key={claim.claim_id} className={flagged.has(claim.claim_id) ? "conflict-claim-flagged" : undefined}>
                <span className="mono small">{claim.claim_id}</span> {claim.statement}
                {flagged.has(claim.claim_id) ? (
                  <>
                    {" "}
                    <Badge tone="danger">contradicted</Badge>
                  </>
                ) : null}
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </div>
  );
}

function ConflictHistory({ api, conflictId }: { api: MemoryApi; conflictId: string }) {
  const latest = useRemote((signal) => api.conflictHistory(conflictId, HISTORY_PAGE, null, signal), [api, conflictId]);
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [cursor, setCursor] = useState<number | null>(null);
  const [olderError, setOlderError] = useState<Error | null>(null);
  const [olderLoading, setOlderLoading] = useState(false);

  useEffect(() => {
    setEvents(latest.data?.events ?? []);
    setCursor(latest.data?.has_more ? latest.data.next_before_seq : null);
  }, [latest.data]);

  async function loadOlder() {
    if (cursor === null) {
      return;
    }
    setOlderLoading(true);
    setOlderError(null);
    try {
      const page = await api.conflictHistory(conflictId, HISTORY_PAGE, cursor);
      setEvents((current) => prependOlder(current, page.events));
      setCursor(page.has_more ? page.next_before_seq : null);
    } catch (err) {
      setOlderError(err instanceof Error ? err : new Error("Could not load older events."));
    } finally {
      setOlderLoading(false);
    }
  }

  return (
    <div className="card">
      <h3>Audit history</h3>
      <p className="muted small">Every detection and decision on this conflict, oldest first. The actor is the authenticated principal.</p>
      {latest.loading && !latest.data ? <Loading label="Loading history…" /> : null}
      {latest.error ? <RemoteError error={latest.error} title="Could not load history" onRetry={latest.reload} /> : null}
      {cursor !== null ? (
        <div className="button-row">
          <button type="button" className="btn btn-small" disabled={olderLoading} onClick={() => void loadOlder()}>
            {olderLoading ? "Loading…" : "Load older events"}
          </button>
        </div>
      ) : null}
      {olderError ? <RemoteError error={olderError} title="Could not load older events" /> : null}
      {latest.data ? (
        <Timeline
          emptyLabel="No audit events."
          steps={events.map((event) => ({
            label: `${humanize(event.event_type)}${event.details && typeof event.details.to_status === "string" ? ` → ${event.details.to_status}` : ""}`,
            detail: `by ${event.actor}${event.details && typeof event.details.resolution === "string" ? ` · ${humanize(event.details.resolution)}` : ""}`,
            at: event.occurred_at ?? undefined,
            reason: event.reason ?? undefined,
            tone:
              event.event_type === "CONFLICT_RESOLVED"
                ? "success"
                : event.event_type === "CONFLICT_DETECTED"
                  ? "warning"
                  : "info",
          }))}
        />
      ) : null}
    </div>
  );
}
