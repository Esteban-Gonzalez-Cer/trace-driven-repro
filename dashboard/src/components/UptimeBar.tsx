import { clock } from "../format";
import type { UptimeCheck } from "../types";

/** One bar per health check, oldest on the left: green up, red down. */
export function UptimeBar({ checks }: { checks: UptimeCheck[] }) {
  if (!checks.length) return <p className="muted">No health checks yet.</p>;
  const up = checks.filter((c) => c.ok).length;
  const percent = ((100 * up) / checks.length).toFixed(up === checks.length ? 0 : 1);
  const last = checks[checks.length - 1];
  return (
    <div>
      <div className="uptime-head">
        <span className={`dot ${last?.ok ? "ok" : "bad"}`} aria-hidden />
        <strong>{last?.ok ? "Up" : "Down"}</strong>
        <span className="muted">
          {percent}% of the last {checks.length} checks
        </span>
      </div>
      <div className="uptime-bar" role="img" aria-label={`${up} of ${checks.length} health checks were up`}>
        {checks.map((c) => (
          <span
            key={c.id}
            className={c.ok ? "ok" : "bad"}
            title={`${clock(c.checked_at)} · ${c.ok ? "up" : c.error ?? "down"}${c.latency_ms !== null ? ` · ${c.latency_ms} ms` : ""}`}
          />
        ))}
      </div>
    </div>
  );
}
