import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { useBackend } from "../auth";
import { Notice } from "../components/AuthCard";
import { ProjectForm } from "../components/ProjectForm";
import { appInstallUrl } from "../format";
import { defaults } from "../projectForm";
import type { ProjectInput, Repo } from "../types";
import { useCommand } from "../useCommand";
import { usePoll } from "../usePoll";

/**
 * Connect GitHub, pick a repository, fill in how it runs. GitHub sends the owner back here after
 * installing the App (the App's setup URL); whatever it adds to the address is not trusted: the
 * page only asks the backend to list the repositories again, and the backend asks GitHub.
 */
export function NewProject() {
  const backend = useBackend();
  const navigate = useNavigate();
  const location = useLocation();
  const repos = usePoll(() => backend.repos(), 0);
  const projects = usePoll(() => backend.projects(), 0);
  const sync = useCommand();
  const [picked, setPicked] = useState<Repo | null>(null);
  const synced = useRef(false);

  const { reload: reloadRepos } = repos;
  const { run } = sync;
  useEffect(() => {
    const back = new URLSearchParams(location.search).has("setup_action");
    if (!back || synced.current) return;
    synced.current = true;
    navigate("/projects/new", { replace: true });
    void run("sync_repos").then(() => reloadRepos());
  }, [location.search, navigate, run, reloadRepos]);

  const install = appInstallUrl(backend.settings.appSlug);
  const used = new Set((projects.data ?? []).map((p) => p.repo_id));
  const free = (repos.data ?? []).filter((r) => !used.has(r.repo_id));

  async function create(repo: Repo, input: ProjectInput): Promise<string | null> {
    try {
      const id = await backend.createProject(repo.repo_id, input);
      navigate(`/projects/${id}`);
      return null;
    } catch (e) {
      return e instanceof Error ? e.message : "could not create the project";
    }
  }

  if (picked) {
    return (
      <div className="stack-lg">
        <h1>New project</h1>
        <div className="card stack">
          <h2 className="mono">{picked.full_name}</h2>
          <ProjectForm
            initial={defaults(picked)}
            submitLabel="Create project"
            onSubmit={(input) => create(picked, input)}
            onCancel={() => setPicked(null)}
          />
        </div>
      </div>
    );
  }

  return (
    <div className="stack-lg">
      <h1>New project</h1>
      <div className="card row spread">
        <h2>GitHub</h2>
        <div className="row">
          {install ? (
            <a className="button" href={install} rel="noopener noreferrer">
              Connect GitHub
            </a>
          ) : (
            <span className="muted small">VITE_GITHUB_APP_SLUG is not set</span>
          )}
          <button
            type="button"
            className="button"
            disabled={sync.waiting}
            onClick={() => void run("sync_repos").then(() => reloadRepos())}
          >
            {sync.waiting ? "Refreshing…" : "Refresh list"}
          </button>
        </div>
      </div>
      {sync.result && <Notice kind="info">{sync.result}</Notice>}
      {repos.error && <Notice kind="error">Could not load the repositories: {repos.error}</Notice>}
      <div className="card">
        <h2>Import a repository</h2>
        {repos.loaded && free.length === 0 && <p className="muted">No repository to import.</p>}
        <ul className="list">
          {free.map((r) => (
            <li key={r.repo_id} className="list-row">
              <span className="mono">{r.full_name}</span>
              <span className="muted small">{r.private ? "private" : "public"}</span>
              <button type="button" className="button small primary" onClick={() => setPicked(r)} aria-label={`Import ${r.full_name}`}>
                Import
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
