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
import { useProject } from "./ProjectShell";

const CHECKS = 90; // 15 minutes of checks, one every 10 s
const DEMO_APP = /\/bookstore-demo$/; // the traffic simulator is only for the demo app (S8)

export function ProjectOverview() {
  const { project } = useProject();
  const backend = useBackend();
  const uptime = usePoll(() => backend.uptime(project.id, CHECKS), 10_000, [project.id]);
  const incidents = usePoll(() => backend.incidents(project.id), 30_000, [project.id]);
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
  const demo = DEMO_APP.test(project.repo?.full_name ?? "");
  return (
    <div className="stack-lg">
      {error && <Notice kind="error">Could not load everything: {error}</Notice>}
      <section className="grid">
        <div className="card span-2">
          <h2>{project.public_url.replace(/^https:\/\//, "")}</h2>
          <UptimeBar checks={uptime.data ?? []} />
        </div>
        <div className="card">
          <h2>Response time</h2>
          <LatencyChart checks={uptime.data ?? []} />
        </div>
        <div className="card stat">
          <h2>Open incidents</h2>
          <div className="big">{incidents.data ? open.length : "–"}</div>
        </div>
        <div className="card stat">
          <h2>AI fixes today</h2>
          <div className="big">
            {fixes.data ?? "–"} <span className="muted">/ {DAILY_FIX_CAP}</span>
          </div>
        </div>
        {demo && (
          <div className="card">
            <h2>Traffic simulator</h2>
            <div className="row">
              <CommandButton name="traffic_start" args={{ project_id: project.id }} label="Start traffic" primary />
              <CommandButton name="traffic_stop" args={{ project_id: project.id }} label="Stop traffic" />
            </div>
          </div>
        )}
      </section>
      <section className="card">
        <div className="row spread">
          <h2>Latest incidents</h2>
          <Link to={`/projects/${project.id}/incidents`}>All incidents →</Link>
        </div>
        {incidents.data && incidents.data.length === 0 && <p className="muted">No crash so far.</p>}
        <ul className="list">
          {(incidents.data ?? []).slice(0, 5).map((i) => (
            <li key={i.id}>
              <Link to={`/projects/${project.id}/incidents/${i.id}`} className="list-row">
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
