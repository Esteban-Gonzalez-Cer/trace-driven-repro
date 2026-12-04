import { STATE_TONE, STEP_LABEL, clock } from "../format";
import type { IncidentEvent } from "../types";

/** The incident's steps as they happened. Every text is the backend's, shown as plain text. */
export function Timeline({ events }: { events: IncidentEvent[] }) {
  if (!events.length) return <p className="muted">Nothing yet.</p>;
  return (
    <ol className="timeline">
      {events.map((e) => (
        <li key={e.id} className={STATE_TONE[e.state]}>
          <span className="marker" aria-hidden />
          <div>
            <div className="timeline-head">
              <strong>{STEP_LABEL[e.step] ?? e.step}</strong>
              <span className={`chip ${STATE_TONE[e.state]}`}>{e.state}</span>
              <time className="muted" dateTime={e.created_at}>
                {clock(e.created_at)}
              </time>
            </div>
            {e.message && <p className="timeline-text">{e.message}</p>}
          </div>
        </li>
      ))}
    </ol>
  );
}
