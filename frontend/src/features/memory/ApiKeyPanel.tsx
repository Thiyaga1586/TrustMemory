import { useEffect, useState } from "react";
import { Badge } from "../../components/shared/Badge";

/** Memory API key entry shared by the Member 2 pages (key kept in sessionStorage by the caller). */
export function ApiKeyPanel({
  apiKey,
  highlight,
  onSave,
  hint = "Any principal can read shared memory, so a key with any role works here.",
}: {
  apiKey: string;
  highlight: boolean;
  onSave: (value: string) => void;
  hint?: string;
}) {
  const [value, setValue] = useState(apiKey);
  // Collapsed until needed: a 401 opens it (auth disabled locally needs no key).
  const [open, setOpen] = useState(highlight);
  useEffect(() => {
    if (highlight) {
      setOpen(true);
    }
  }, [highlight]);

  if (!open) {
    return (
      <div className="button-row explorer-key-row">
        {apiKey ? (
          <Badge tone="success">API key set for this tab</Badge>
        ) : (
          <Badge tone="neutral">No API key (backend auth disabled)</Badge>
        )}
        <button type="button" className="btn btn-small" onClick={() => setOpen(true)}>
          Change key
        </button>
      </div>
    );
  }
  return (
    <section className={`card ${highlight ? "explorer-key-alert" : ""}`} aria-label="Memory API key">
      <form
        className="controls-row"
        onSubmit={(event) => {
          event.preventDefault();
          onSave(value.trim());
          setOpen(false);
        }}
      >
        <label className="grow">
          Memory API key
          <input
            type="password"
            autoComplete="off"
            value={value}
            placeholder="Bearer token configured in MEMORY_API_KEYS"
            onChange={(event) => setValue(event.target.value)}
          />
        </label>
        <div className="button-row">
          <button type="submit" className="btn btn-primary">
            Use key
          </button>
          {apiKey ? (
            <button
              type="button"
              className="btn btn-danger-outline"
              onClick={() => {
                setValue("");
                onSave("");
              }}
            >
              Forget key
            </button>
          ) : null}
        </div>
      </form>
      <p className="muted small">
        {hint} The key is kept only for this browser
        tab (sessionStorage) and sent as an Authorization header. Leave it empty if the backend runs with
        MEMORY_API_AUTH_MODE=disabled.
      </p>
    </section>
  );
}
