import { Badge } from "./Badge";

export function SimulationNotice({
  simulated,
  notes,
  compact = false,
}: {
  simulated: boolean;
  notes?: string[];
  compact?: boolean;
}) {
  if (!simulated) {
    return (
      <div className={`banner banner-info ${compact ? "banner-compact" : ""}`}>
        <strong>LIVE / non-simulated:</strong> no FAKE dependency was reported for this result.
      </div>
    );
  }
  return (
    <div className={`banner banner-fake ${compact ? "banner-compact" : ""}`} role="note">
      <div className="banner-title">
        <Badge tone="fake">SIMULATED - FAKE</Badge> Simulated dependencies were used
      </div>
      <div>
        Fake provider and/or fake Member 2/3 adapters produced this result deterministically. It is not proof of real
        model reasoning, real memory retrieval or independent verification.
      </div>
      {notes && notes.length > 0 ? (
        <ul className="tight-list">
          {notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
