import type { ReactNode } from "react";
import { ErrorBanner } from "../../components/shared/ErrorBanner";
import { isAuthError, isForbidden } from "./api";
import { pageRange, previousOffset } from "./format";

export function Loading({ label }: { label: string }) {
  return (
    <p className="muted small explorer-loading" role="status" aria-live="polite">
      {label}
    </p>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <div className="empty-state">{children}</div>;
}

/** Error with a hint for the two cases users can fix themselves (key missing, role missing). */
export function RemoteError({ error, title, onRetry }: { error: Error; title: string; onRetry?: () => void }) {
  let hint: string | null = null;
  if (isAuthError(error)) {
    hint = "Enter a valid Memory API key above (or run the backend with MEMORY_API_AUTH_MODE=disabled for local development).";
  } else if (isForbidden(error)) {
    hint = "Your API key is valid but its principal is not allowed to read this.";
  }
  return (
    <div>
      <ErrorBanner error={error} title={title} />
      {hint ? <p className="muted small">{hint}</p> : null}
      {onRetry ? (
        <div className="button-row">
          <button type="button" className="btn btn-small" onClick={onRetry}>
            Retry
          </button>
        </div>
      ) : null}
    </div>
  );
}

export function OffsetPager({
  offset,
  limit,
  count,
  hasMore,
  nextOffset,
  loading,
  onChange,
  label = "Pagination",
}: {
  offset: number;
  limit: number;
  count: number;
  hasMore: boolean;
  nextOffset: number | null;
  loading: boolean;
  onChange: (offset: number) => void;
  label?: string;
}) {
  return (
    <nav className="explorer-pager" aria-label={label}>
      <button
        type="button"
        className="btn btn-small"
        disabled={loading || offset === 0}
        onClick={() => onChange(previousOffset(offset, limit))}
      >
        ← Previous
      </button>
      <span className="muted small">{pageRange(offset, count)}</span>
      <button
        type="button"
        className="btn btn-small"
        disabled={loading || !hasMore || nextOffset === null}
        onClick={() => nextOffset !== null && onChange(nextOffset)}
      >
        Next →
      </button>
    </nav>
  );
}
