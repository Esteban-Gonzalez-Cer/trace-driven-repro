import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { useBackend } from "../auth";
import { Notice } from "../components/AuthCard";
import { CommandButton } from "../components/CommandButton";
import { DiffView } from "../components/DiffView";
import { StatusChip } from "../components/StatusChip";
import { Timeline } from "../components/Timeline";
import { ago, safePrUrl } from "../format";
import type { IncidentEvent } from "../types";
import { usePoll } from "../usePoll";

interface CrashSummary {
  exception?: string;
  message?: string;
  frame?: { file?: string; function?: string; lineno?: number; context_line?: string; vars?: Record<string, string> };
  request?: { method?: string; path?: string } | null;
  release?: string | null;
}

function crashOf(events: IncidentEvent[]): CrashSummary | null {
  const detected = events.find((e) => e.step === "detected");
  return detected ? (detected.details as CrashSummary) : null;
}

export function IncidentDetail() {
  const id = Number(useParams().id);
  const backend = useBackend();
  const incident = usePoll(() => backend.incident(id), 0, [id]);
  const job = usePoll(() => backend.latestJob(id), 0, [id]);
  const [events, setEvents] = useState<IncidentEvent[]>([]);
  const [error, setError] = useState<string | null>(null);

  const { reload: reloadIncident } = incident;
  const { reload: reloadJob } = job;
  useEffect(() => {
    if (!Number.isInteger(id) || id < 1) return;
    let live = true;
    backend.events(id).then(
      (rows) => live && setEvents(rows),
      (e: unknown) => live && setError(e instanceof Error ? e.message : "could not load"),
    );
    const stop = backend.watchEvents(id, (event) => {
      setEvents((now) => (now.some((e) => e.id === event.id) ? now : [...now, event].sort((a, b) => a.id - b.id)));
      void reloadIncident();
      void reloadJob();
    });
    return () => {
      live = false;
      stop();
    };
  }, [backend, id, reloadIncident, reloadJob]);

  if (!Number.isInteger(id) || id < 1) return <Notice kind="error">No such incident.</Notice>;
  const row = incident.data;
  if (incident.error || error) return <Notice kind="error">Could not load the incident: {incident.error ?? error}</Notice>;
  if (!row) return <p className="muted">{incident.loaded ? "No such incident." : "Loading…"}</p>;

  const crash = crashOf(events);
  const fix = job.data;
  const pr = safePrUrl(row.pr_url);
  const replay = fix?.replay_result;
  return (
    <div className="stack-lg">
      <p>
        <Link to="/incidents">← Incidents</Link>
      </p>
      <div className="row spread">
        <div>
          <h1 className="mono">{row.exception_type}</h1>
          <p className="muted">
            {row.event_count} event{row.event_count === 1 ? "" : "s"} · first {ago(row.first_seen)} · last {ago(row.last_seen)}
            {row.release_sha ? ` · release ${row.release_sha.slice(0, 12)}` : ""}
          </p>
        </div>
        <div className="row">
          <StatusChip status={row.status} />
          {(row.status === "not_fixed" || row.status === "new") && (
            <CommandButton name="retry_fix" args={{ incident_id: row.id }} label="Retry fix" />
          )}
        </div>
      </div>

      {pr && (
        <div className="card highlight">
          <strong>Draft pull request:</strong>{" "}
          <a href={pr} target="_blank" rel="noopener noreferrer">
            {pr.replace("https://github.com/", "")}
          </a>
          <span className="muted"> · for a person to review; never merged automatically</span>
        </div>
      )}

      <section className="grid">
        <div className="card span-2">
          <h2>Crash</h2>
          <p className="mono">{row.message}</p>
          {crash?.frame && (
            <>
              <p className="muted mono small">
                {crash.frame.file}:{crash.frame.lineno} in {crash.frame.function}
              </p>
              {crash.frame.context_line && <pre className="code">{crash.frame.context_line.trim()}</pre>}
              {crash.frame.vars && Object.keys(crash.frame.vars).length > 0 && (
                <table className="table vars">
                  <caption className="muted">Local variables at the crash</caption>
                  <tbody>
                    {Object.entries(crash.frame.vars).map(([name, value]) => (
                      <tr key={name}>
                        <td className="mono">{name}</td>
                        <td className="mono small">{value}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          )}
          {crash?.request && (
            <p className="muted small">
              Request: <span className="mono">{crash.request.method} {crash.request.path}</span>
            </p>
          )}
        </div>
        <div className="card">
          <h2>Timeline</h2>
          <Timeline events={events} />
        </div>
      </section>

      {fix && (
        <section className="stack-lg">
          {fix.explanation && (
            <div className="card">
              <h2>The model's explanation</h2>
              <p className="muted small">Its own words, not checked.</p>
              <blockquote className="quote">{fix.explanation}</blockquote>
            </div>
          )}
          {fix.diff && (
            <div className="card">
              <h2>The patch</h2>
              <DiffView diff={fix.diff} />
            </div>
          )}
          {fix.crash_check && (
            <div className="card">
              <h2>The model's crash check</h2>
              <p className="muted small">A test the model wrote that should fail on the bug and pass with the fix.</p>
              <pre className="code">{fix.crash_check}</pre>
            </div>
          )}
          {replay && (
            <div className="card">
              <h2>Replay</h2>
              <p>
                <span className={`chip ${replay.verdict === "fixed" ? "ok" : replay.verdict === "still_failing" ? "bad" : "muted"}`}>
                  {replay.verdict.replace("_", " ")}
                </span>{" "}
                {replay.summary}
              </p>
              <div className="row">
                <div>
                  <h3>Before the fix</h3>
                  <p className="mono">{replay.before.status ?? replay.before.error}</p>
                </div>
                <div>
                  <h3>After the fix</h3>
                  <p className="mono">{replay.after.status ?? replay.after.error}</p>
                </div>
              </div>
              {replay.after.body && <pre className="code small">{replay.after.body}</pre>}
            </div>
          )}
          <p className="muted small">
            Fix job {fix.id}: {fix.state} · {fix.tokens.toLocaleString()} tokens
          </p>
        </section>
      )}
    </div>
  );
}
