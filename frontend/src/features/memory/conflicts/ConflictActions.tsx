import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { ApiError } from "../../../api";
import type { MemoryApi } from "../api";
import { RemoteError } from "../ExplorerStates";
import {
  NOTES_MAX,
  RESOLUTION_OPTIONS,
  actionLabel,
  allowedActions,
  textRequirement,
  validateText,
} from "./conflictFormat";
import type { ReviewAction } from "./conflictFormat";
import type { ConflictResolution, ConflictView, Whoami } from "./types";

/**
 * Review, resolve, dismiss and reopen. The reviewer identity is never typed in: the server
 * records the principal of the API key (shown here from /whoami) as the audit actor.
 */
export function ConflictActions({
  api,
  conflict,
  identity,
  onChanged,
  onStale,
}: {
  api: MemoryApi;
  conflict: ConflictView;
  identity: Whoami | null;
  onChanged: (updated: ConflictView) => void;
  onStale: () => void;
}) {
  const canReview = identity?.permissions.review_conflicts ?? false;
  const actions = allowedActions(conflict.status, canReview);
  const [active, setActive] = useState<ReviewAction | null>(null);
  const [text, setText] = useState("");
  const [resolution, setResolution] = useState<ConflictResolution>("KEEP_BOTH_SCOPED");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [touched, setTouched] = useState(false);

  // A different conflict, or a status change, closes any open form.
  useEffect(() => {
    setActive(null);
    setText("");
    setError(null);
    setTouched(false);
  }, [conflict.conflict_id, conflict.status]);

  if (!identity) {
    return <p className="muted small">Checking your permissions…</p>;
  }
  if (!canReview) {
    return (
      <div className="banner banner-info banner-compact">
        Signed in as <span className="mono">{identity.principal_id}</span>, which may read conflicts but not review them
        (needs the conflict_reviewer role).
      </div>
    );
  }

  const requirement = active ? textRequirement(active) : null;
  const validation = requirement ? validateText(text, requirement.required) : null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setTouched(true);
    if (!active || validation) {
      return;
    }
    setBusy(true);
    setError(null);
    const note = text.trim();
    try {
      let updated: ConflictView;
      switch (active) {
        case "review":
          updated = await api.startReview(conflict.conflict_id, note || null);
          break;
        case "resolve":
          updated = await api.resolve(conflict.conflict_id, resolution, note, conflict.status);
          break;
        case "dismiss":
          updated = await api.dismiss(conflict.conflict_id, note, conflict.status);
          break;
        case "reopen":
          updated = await api.reopen(conflict.conflict_id, note);
          break;
      }
      onChanged(updated);
    } catch (err) {
      setError(err instanceof Error ? err : new Error("The action failed."));
    } finally {
      setBusy(false);
    }
  }

  const stale = error instanceof ApiError && error.status === 409;

  return (
    <div>
      <div className="button-row conflict-action-row">
        {actions.map((action) => (
          <button
            key={action}
            type="button"
            className={`btn btn-small ${action === "dismiss" ? "btn-danger-outline" : action === "resolve" ? "btn-primary" : ""}`}
            aria-pressed={active === action}
            disabled={busy}
            onClick={() => {
              setActive(active === action ? null : action);
              setError(null);
              setTouched(false);
            }}
          >
            {actionLabel(action, conflict.status)}
          </button>
        ))}
      </div>

      {active && requirement ? (
        <form className="conflict-action-form" onSubmit={(event) => void submit(event)} aria-label={actionLabel(active, conflict.status)}>
          {active === "resolve" ? (
            <label className="stacked">
              Resolution
              <select value={resolution} onChange={(event) => setResolution(event.target.value as ConflictResolution)}>
                {RESOLUTION_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
              <span className="muted small conflict-help">
                {RESOLUTION_OPTIONS.find((option) => option.value === resolution)?.help} Recording a resolution does not
                change either lesson&apos;s lifecycle status; a curator applies it separately.
              </span>
            </label>
          ) : null}
          <label className="stacked">
            {requirement.label}
            <textarea
              rows={3}
              value={text}
              maxLength={NOTES_MAX + 200}
              aria-invalid={touched && validation !== null}
              onChange={(event) => setText(event.target.value)}
              onBlur={() => setTouched(true)}
            />
            <span className="muted small">
              {text.trim().length}/{NOTES_MAX}
            </span>
          </label>
          {touched && validation ? (
            <div className="banner banner-warning banner-compact" role="alert">
              {validation}
            </div>
          ) : null}
          <p className="muted small">
            Recorded as <span className="mono">{identity.principal_id}</span> (from your API key) in the conflict&apos;s
            audit history.
          </p>
          <div className="button-row">
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? "Saving…" : `Confirm: ${actionLabel(active, conflict.status).toLowerCase()}`}
            </button>
            <button type="button" className="btn" disabled={busy} onClick={() => setActive(null)}>
              Cancel
            </button>
          </div>
        </form>
      ) : null}

      {error ? (
        <>
          <RemoteError error={error} title="The action was not applied" />
          {stale ? (
            <div className="button-row">
              <span className="muted small">Someone else changed this conflict. Reload it and try again.</span>
              <button type="button" className="btn btn-small" onClick={onStale}>
                Reload conflict
              </button>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
