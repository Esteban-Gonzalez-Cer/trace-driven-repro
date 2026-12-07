import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { useBackend } from "../auth";
import { Notice } from "../components/AuthCard";
import { CommandButton } from "../components/CommandButton";
import { DiffView } from "../components/DiffView";
import { StatusChip } from "../components/StatusChip";
import { Timeline } from "../components/Timeline";
import { ago, isRecord, safePrUrl, shown } from "../format";
import type { IncidentEvent } from "../types";
import { usePoll } from "../usePoll";
import { useProject } from "./ProjectShell";

/** What the page shows of a crash, already turned into text. */
interface CrashSummary {
  frame: { where: string; contextLine: string; vars: [string, string][] } | null;
  request: string | null;
}

/**
 * The crash as the "detected" event stored it. That JSON comes from the app that crashed, so every
 * field is checked: a wrong type becomes text (or is left out) instead of breaking the page.
 */
function crashOf(events: IncidentEvent[]): CrashSummary | null {
  const details = events.find((e) => e.step === "detected")?.details;
  if (!isRecord(details)) return null;
  const frame = isRecord(details.frame) ? details.frame : null;
  const request = isRecord(details.request) ? details.request : null;
  return {
    frame: frame && {
      where: `${shown(frame.file)}:${shown(frame.lineno)} in ${shown(frame.function)}`,
      contextLine: shown(frame.context_line).trim(),
      vars: isRecord(frame.vars) ? Object.entries(frame.vars).map(([name, value]) => [name, shown(value)]) : [],
    },
    request: request && `${shown(request.method)} ${shown(request.path)}`.trim(),
  };
}

const VERDICT_TONE: Record<string, string> = { fixed: "ok", still_failing: "bad" };

/** One side of the replay (before or after the fix): its HTTP status, or else its error. */
function replyOf(reply: unknown): { line: string; body: string } {
  if (!isRecord(reply)) return { line: shown(reply), body: "" };
  return { line: shown(reply.status ?? reply.error), body: shown(reply.body) };
}

/** The replay result as text; null when there is none or it is not an object at all. */
function replayOf(result: unknown) {
  if (!isRecord(result)) return null;
  const verdict = shown(result.verdict);
  return {
    verdict: verdict.replace(/_/g, " "),
    tone: VERDICT_TONE[verdict] ?? "muted",
    summary: shown(result.summary),
    before: replyOf(result.before),
    after: replyOf(result.after),
  };
}

export function IncidentDetail() {
  const { project } = useProject();
  const id = Number(useParams().incidentId);
  const backend = useBackend();
  const incident = usePoll(() => backend.incident(id), 0, [id]);
  const job = usePoll(() => backend.latestJob(id), 0, [id]);
  const [events, setEvents] = useState<IncidentEvent[]>([]);
  const [error, setError] = useState<string | null>(null);

  const { reload: reloadIncident } = incident;
  const { reload: reloadJob } = job;
  useEffect(() => {
    setEvents([]);
    setError(null);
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
  // The row must be this incident of this project, never one still on screen from before.
  if (!row || row.id !== id || row.project_id !== project.id) {
    return <p className="muted">{incident.loaded ? "No such incident." : "Loading…"}</p>;
  }

  const crash = crashOf(events.filter((e) => e.incident_id === id));
  const fix = job.data?.incident_id === id ? job.data : null;
  const pr = safePrUrl(row.pr_url);
  const replay = replayOf(fix?.replay_result);
  return (
    <div className="stack-lg">
      <p>
        <Link to={`/projects/${project.id}/incidents`}>← Incidents</Link>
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
        </div>
      )}

      <section className="grid">
        <div className="card span-2">
          <h2>Crash</h2>
          <p className="mono">{row.message}</p>
          {crash?.frame && (
            <>
              <p className="muted mono small">{crash.frame.where}</p>
              {crash.frame.contextLine && <pre className="code">{crash.frame.contextLine}</pre>}
              {crash.frame.vars.length > 0 && (
                <table className="table vars">
                  <caption className="muted">Variables</caption>
                  <tbody>
                    {crash.frame.vars.map(([name, value]) => (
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
              Request: <span className="mono">{crash.request}</span>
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
              <pre className="code">{fix.crash_check}</pre>
            </div>
          )}
          {replay && (
            <div className="card">
              <h2>Replay</h2>
              <p>
                <span className={`chip ${replay.tone}`}>{replay.verdict}</span>{" "}
                {replay.summary}
              </p>
              <div className="row">
                <div>
                  <h3>Before the fix</h3>
                  <p className="mono">{replay.before.line}</p>
                </div>
                <div>
                  <h3>After the fix</h3>
                  <p className="mono">{replay.after.line}</p>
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
