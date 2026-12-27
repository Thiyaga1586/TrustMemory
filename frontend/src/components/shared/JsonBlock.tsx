export function JsonBlock({ value, summary = "Raw JSON", open = false }: { value: unknown; summary?: string; open?: boolean }) {
  return (
    <details className="json-details" open={open}>
      <summary>{summary}</summary>
      <pre className="code-block">{JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}
