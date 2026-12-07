import { useEffect } from "react";
import { Link, NavLink, Outlet, useOutletContext, useParams } from "react-router-dom";

import { useBackend } from "../auth";
import { Notice } from "../components/AuthCard";
import { ProjectChip } from "../components/StatusChip";
import { repoUrl } from "../format";
import type { Project } from "../types";
import { usePoll } from "../usePoll";

export interface ProjectContext {
  project: Project;
  reload: () => Promise<void>;
}

/** The project's pages share its header and tabs; they get the project from here. */
export function useProject(): ProjectContext {
  return useOutletContext<ProjectContext>();
}

export function ProjectShell() {
  const id = Number(useParams().projectId);
  const valid = Number.isInteger(id) && id > 0;
  const backend = useBackend();
  const project = usePoll(() => (valid ? backend.project(id) : Promise.resolve(null)), 30_000, [id]);
  const { reload } = project;
  useEffect(() => backend.watchProjects(() => void reload()), [backend, reload]);

  if (project.error) return <Notice kind="error">Could not load the project: {project.error}</Notice>;
  // Only this project's row: never the one still on screen from the previous address.
  const row = project.data?.id === id ? project.data : null;
  if (!row) {
    return project.loaded || !valid ? (
      <div className="stack">
        <p className="muted">No such project.</p>
        <Link to="/">← Projects</Link>
      </div>
    ) : (
      <p className="muted">Loading…</p>
    );
  }
  const github = repoUrl(row.repo?.full_name);
  return (
    <div className="stack-lg">
      <div className="row spread">
        <div>
          <p className="small">
            <Link to="/">Projects</Link>
          </p>
          <h1>{row.name}</h1>
          <p className="muted small mono">
            {github ? (
              <a href={github} rel="noopener noreferrer" target="_blank">
                {row.repo?.full_name}
              </a>
            ) : (
              "repository not linked"
            )}
            {` · ${row.branch}`}
          </p>
        </div>
        <ProjectChip status={row.status} />
      </div>
      {row.status === "error" && <Notice kind="error">{row.status_message || "The project needs attention."}</Notice>}
      <nav className="tabs">
        <NavLink to={`/projects/${row.id}`} end>
          Overview
        </NavLink>
        <NavLink to={`/projects/${row.id}/incidents`}>Incidents</NavLink>
        <NavLink to={`/projects/${row.id}/settings`}>Settings</NavLink>
      </nav>
      <Outlet context={{ project: row, reload } satisfies ProjectContext} />
    </div>
  );
}
