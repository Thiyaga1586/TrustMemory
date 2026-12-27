import { toneForStatus } from "./Badge";

export interface TimelineStep {
  label: string;
  detail?: string;
  tone?: string;
  at?: string;
  reason?: string;
  data?: unknown;
}

export function Timeline({ steps, emptyLabel = "No steps recorded." }: { steps: TimelineStep[]; emptyLabel?: string }) {
  if (steps.length === 0) {
    return <p className="muted">{emptyLabel}</p>;
  }
  return (
    <ol className="timeline">
      {steps.map((step, index) => (
        <li key={`${index}-${step.label}`} className={`timeline-item tone-${step.tone ?? toneForStatus(step.label)}`}>
          <div className="timeline-marker" />
          <div className="timeline-body">
            <div className="timeline-title">
              <span>{step.label}</span>
              {step.at ? <span className="muted small">{formatTime(step.at)}</span> : null}
            </div>
            {step.detail ? <div className="small">{step.detail}</div> : null}
            {step.reason ? <div className="muted small">Reason: {step.reason}</div> : null}
            {step.data !== undefined ? (
              <pre className="code-inline">{JSON.stringify(step.data, null, 2)}</pre>
            ) : null}
          </div>
        </li>
      ))}
    </ol>
  );
}

export function formatTime(value: string | undefined | null): string {
  if (!value) {
    return "";
  }
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleTimeString();
}
