import { useEffect } from "react";
import { Link } from "react-router-dom";

import { useBackend } from "../auth";
import { Notice } from "../components/AuthCard";
import { CommandButton } from "../components/CommandButton";
import { LatencyChart } from "../components/LatencyChart";
import { StatusChip } from "../components/StatusChip";
import { UptimeBar } from "../components/UptimeBar";
import { DAILY_FIX_CAP, ago, startOfUtcDay } from "../format";
import { usePoll } from "../usePoll";

const CHECKS = 90; // 15 minutes of checks, one every 10 s

export function Overview() {
  const backend = useBackend();
  const uptime = usePoll(() => backend.uptime(CHECKS), 10_000);
  const incidents = usePoll(() => backend.incidents(), 30_000);
  const fixes = usePoll(() => backend.fixesSince(startOfUtcDay()), 30_000);

  const { reload: reloadIncidents } = incidents;
  const { reload: reloadFixes } = fixes;
  useEffect(
    () =>
      backend.watchIncidents(() => {
        void reloadIncidents();
        void reloadFixes();
      }),
    [backend, reloadIncidents, reloadFixes],
  );

  const open = (incidents.data ?? []).filter((i) => i.status !== "pr_opened");
  const error = uptime.error ?? incidents.error ?? fixes.error;
  return (
    <div className="stack-lg">
      <h1>Overview</h1>
      {error && <Notice kind="error">Could not load everything: {error}</Notice>}
      <section className="grid">
        <div className="card span-2">
          <h2>Bookstore app</h2>
          <UptimeBar checks={uptime.data ?? []} />
        </div>
        <div className="card">
          <h2>Response time</h2>
          <LatencyChart checks={uptime.data ?? []} />
        </div>
        <div className="card stat">
          <h2>Open incidents</h2>
          <div className="big">{incidents.data ? open.length : "–"}</div>
          <p className="muted">without a draft pull request yet</p>
        </div>
        <div className="card stat">
          <h2>AI fixes today</h2>
          <div className="big">
            {fixes.data ?? "–"} <span className="muted">/ {DAILY_FIX_CAP}</span>
          </div>
          <p className="muted">the daily cap (UTC)</p>
        </div>
        <div className="card">
          <h2>Traffic simulator</h2>
          <p className="muted">Simulated shoppers browse, search and check out; some hit the bugs.</p>
          <div className="row">
            <CommandButton name="traffic_start" label="Start traffic" primary />
            <CommandButton name="traffic_stop" label="Stop traffic" />
          </div>
        </div>
      </section>
      <section className="card">
        <div className="row spread">
          <h2>Latest incidents</h2>
          <Link to="/incidents">All incidents →</Link>
        </div>
        {incidents.data && incidents.data.length === 0 && <p className="muted">No crash so far.</p>}
        <ul className="list">
          {(incidents.data ?? []).slice(0, 5).map((i) => (
            <li key={i.id}>
              <Link to={`/incidents/${i.id}`} className="list-row">
                <span className="mono">{i.exception_type}</span>
                <span className="muted ellipsis">{i.function ? `in ${i.function}` : ""}</span>
                <StatusChip status={i.status} />
                <span className="muted">{ago(i.last_seen)}</span>
              </Link>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
