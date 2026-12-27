import type { ReactNode } from "react";

export type BadgeTone = "neutral" | "info" | "success" | "warning" | "danger" | "fake" | "live";

export function Badge({ children, tone = "neutral", title }: { children: ReactNode; tone?: BadgeTone; title?: string }) {
  return (
    <span className={`badge badge-${tone}`} title={title}>
      {children}
    </span>
  );
}

export function toneForStatus(value: string | null | undefined): BadgeTone {
  switch ((value ?? "").toUpperCase()) {
    case "COMPLETED":
    case "VERIFIED":
    case "SUCCESS":
    case "IMPROVED":
    case "SUPPORTED":
    case "OK":
      return "success";
    case "NEEDS_REVIEW":
    case "CONDITIONAL":
    case "CANDIDATE":
    case "PARTIAL":
    case "INSUFFICIENT_EVIDENCE":
    case "ABSTAINED":
    case "TIMEOUT":
      return "warning";
    case "FAILED":
    case "CONTRADICTED":
    case "QUARANTINED":
    case "DEPRECATED":
    case "CANCELLED":
    case "FAILURE":
      return "danger";
    case "RUNNING":
    case "PENDING":
    case "VERIFYING":
      return "info";
    case "FAKE":
      return "fake";
    case "LIVE":
      return "live";
    default:
      return "neutral";
  }
}

export function StatusBadge({ value, label }: { value: string | null | undefined; label?: string }) {
  if (!value) {
    return <Badge tone="neutral">{label ?? "NONE"}</Badge>;
  }
  return (
    <Badge tone={toneForStatus(value)}>
      {label ? `${label}: ` : ""}
      {value}
    </Badge>
  );
}

export function ModeBadge({ mode }: { mode: "FAKE" | "LIVE" | string | null | undefined }) {
  const isFake = (mode ?? "").toUpperCase() === "FAKE";
  return (
    <Badge tone={isFake ? "fake" : "live"} title={isFake ? "Simulated dependency: output is not live evidence." : "Live provider/dependency."}>
      {isFake ? "FAKE (simulated)" : mode ?? "UNKNOWN"}
    </Badge>
  );
}
