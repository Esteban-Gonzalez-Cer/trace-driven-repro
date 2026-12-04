import type { UptimeCheck } from "../types";

const W = 600;
const H = 120;
const PAD = 6;

/** Response time of each health check, as a line. */
export function LatencyChart({ checks }: { checks: UptimeCheck[] }) {
  const points = checks.filter((c) => c.latency_ms !== null) as (UptimeCheck & { latency_ms: number })[];
  if (points.length < 2) return <p className="muted">Not enough health checks for a chart yet.</p>;
  const max = Math.max(...points.map((p) => p.latency_ms), 1);
  const x = (i: number) => PAD + (i * (W - 2 * PAD)) / (points.length - 1);
  const y = (ms: number) => H - PAD - (ms / max) * (H - 2 * PAD);
  const line = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.latency_ms).toFixed(1)}`).join(" ");
  const sorted = points.map((p) => p.latency_ms).sort((a, b) => a - b);
  const median = sorted[Math.floor(sorted.length / 2)] ?? 0;
  return (
    <figure className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label={`Response time, median ${median} ms`}>
        <path d={`${line} L${x(points.length - 1)},${H - PAD} L${x(0)},${H - PAD} Z`} className="area" />
        <path d={line} className="line" />
      </svg>
      <figcaption className="muted">
        median {median} ms · max {max} ms
      </figcaption>
    </figure>
  );
}
