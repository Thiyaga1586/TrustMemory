import type { ApiError } from "../../api";

export function ErrorBanner({ error, title = "Request failed" }: { error: ApiError | Error | null; title?: string }) {
  if (!error) {
    return null;
  }
  const apiError = error instanceof Error && "code" in error ? (error as ApiError) : null;
  return (
    <div className="banner banner-danger" role="alert">
      <div className="banner-title">
        {title}
        {apiError ? (
          <span className="mono">
            {" "}
            [{apiError.code}
            {apiError.status ? ` - HTTP ${apiError.status}` : ""}]
          </span>
        ) : null}
      </div>
      <div>{error.message}</div>
      {apiError?.correlationId ? <div className="muted small">Correlation ID: {apiError.correlationId}</div> : null}
      {apiError && Object.keys(apiError.details).length > 0 ? (
        <pre className="code-inline">{JSON.stringify(apiError.details, null, 2)}</pre>
      ) : null}
    </div>
  );
}
