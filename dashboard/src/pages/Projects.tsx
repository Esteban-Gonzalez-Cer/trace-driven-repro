import { useEffect } from "react";
import { Link } from "react-router-dom";

import { useBackend } from "../auth";
import { Notice } from "../components/AuthCard";
import { ProjectChip } from "../components/StatusChip";
import { DAILY_FIX_CAP, ago, startOfUtcDay } from "../format";
import type { Project, UptimeCheck } from "../types";
import { usePoll } from "../usePoll";

/** Every project, with its status, its server's last check and its open incidents. */
export function Projects() {
  const backend = useBackend();
  const projects = usePoll(() => backend.projects(), 30_000);
  const incidents = usePoll(() => backend.incidents(), 30_000);
  const fixes = usePoll(() => backend.fixesSince(startOfUtcDay()), 30_000);
  const { reload } = projects;
  const { reload: reloadIncidents } = incidents;
  useEffect(() => backend.watchProjects(() => void reload()), [backend, reload]);
  useEffect(() => backend.watchIncidents(() => void reloadIncidents()), [backend, reloadIncidents]);

  const error = projects.error ?? incidents.error;
  const open = (id: number) => (incidents.data ?? []).filter((i) => i.project_id === id && i.status !== "pr_opened").length;
  return (
    <div className="stack-lg">
      <div className="row spread">
        <h1>Projects</h1>
        <div className="row">
          <span className="muted small">
            AI fixes today: {fixes.data ?? "–"} / {DAILY_FIX_CAP}
          </span>
          <Link to="/projects/new" className="button primary">
            New project
          </Link>
        </div>
      </div>
      {error && <Notice kind="error">Could not load everything: {error}</Notice>}
      {projects.data?.length === 0 && (
        <div className="card">
          <p>No project yet.</p>
          <p>
            <Link to="/projects/new">Connect a repository →</Link>
          </p>
        </div>
      )}
      <div className="project-grid">
        {(projects.data ?? []).map((p) => (
          <ProjectCard key={p.id} project={p} openIncidents={incidents.data ? open(p.id) : null} />
        ))}
      </div>
    </div>
  );
}

function ProjectCard({ project, openIncidents }: { project: Project; openIncidents: number | null }) {
  const backend = useBackend();
  const last = usePoll<UptimeCheck[]>(() => backend.uptime(project.id, 1), 30_000, [project.id]);
  const check = last.data?.[0];
  return (
    <Link to={`/projects/${project.id}`} className="card project-card stack">
      <div className="row spread">
        <h3>{project.name}</h3>
        <ProjectChip status={project.status} />
      </div>
      <p className="muted small mono">{project.repo?.full_name ?? "repository not linked"}</p>
      <p className="small">
        {check ? (
          <span className={check.ok ? "" : "down"}>
            {check.ok ? "Up" : "Down"} · {ago(check.checked_at)}
          </span>
        ) : (
          <span className="muted">No health check yet</span>
        )}
        {" · "}
        {openIncidents === null ? "–" : openIncidents} open incident{openIncidents === 1 ? "" : "s"}
      </p>
      {project.status === "error" && <p className="small down ellipsis">{project.status_message}</p>}
    </Link>
  );
}
