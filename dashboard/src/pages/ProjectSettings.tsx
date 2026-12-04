import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { useBackend } from "../auth";
import { Notice } from "../components/AuthCard";
import { CopyField } from "../components/CopyField";
import { ProjectForm } from "../components/ProjectForm";
import { dsnFor, setupSnippet } from "../format";
import { changes } from "../projectForm";
import type { Project, ProjectInput } from "../types";
import { useProject } from "./ProjectShell";

function inputOf(p: Project): ProjectInput {
  const { name, branch, python_version, lock_file, server_kind, app_module, health_path, public_url } = p;
  return { name, branch, python_version, lock_file, server_kind, app_module, health_path, public_url };
}

export function ProjectSettings() {
  const { project, reload } = useProject();
  const backend = useBackend();
  const navigate = useNavigate();
  const [saved, setSaved] = useState(false);
  const [rotating, setRotating] = useState<"idle" | "confirm" | "busy">("idle");
  const [rotateError, setRotateError] = useState<string | null>(null);
  const [typed, setTyped] = useState("");
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const dsn = dsnFor(backend.settings.supabaseUrl, project);
  const before = inputOf(project);

  async function save(input: ProjectInput): Promise<string | null> {
    const changed = changes(before, input);
    setSaved(false);
    if (Object.keys(changed).length === 0) return null;
    try {
      await backend.updateProject(project.id, changed);
      await reload();
      setSaved(true);
      return null;
    } catch (e) {
      return e instanceof Error ? e.message : "could not save";
    }
  }

  async function rotate() {
    setRotating("busy");
    setRotateError(null);
    try {
      await backend.rotateKey(project.id);
      await reload();
    } catch (e) {
      setRotateError(e instanceof Error ? e.message : "could not rotate the key");
    }
    setRotating("idle");
  }

  async function remove() {
    setDeleteError(null);
    try {
      await backend.deleteProject(project.id);
      navigate("/");
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : "could not delete the project");
    }
  }

  return (
    <div className="stack-lg">
      <section className="card stack">
        <h2>Settings</h2>
        <ProjectForm key={project.id} initial={before} submitLabel="Save" onSubmit={save} />
        {saved && <Notice kind="info">Saved.</Notice>}
      </section>

      <section className="card stack">
        <h2>Error reporting</h2>
        <CopyField label="DSN" value={dsn} />
        <CopyField label="Setup" value={setupSnippet(dsn)} multiline />
        <div className="row">
          {rotating === "confirm" ? (
            <>
              <span className="small">The current DSN stops working at once.</span>
              <button type="button" className="button danger-button" onClick={() => void rotate()}>
                Rotate key
              </button>
              <button type="button" className="button" onClick={() => setRotating("idle")}>
                Cancel
              </button>
            </>
          ) : (
            <button type="button" className="button" disabled={rotating === "busy"} onClick={() => setRotating("confirm")}>
              {rotating === "busy" ? "Rotating…" : "Rotate key"}
            </button>
          )}
        </div>
        {rotateError && <Notice kind="error">{rotateError}</Notice>}
      </section>

      <section className="card stack danger">
        <h2>Delete project</h2>
        <label>
          Type {project.name} to confirm
          <input value={typed} onChange={(e) => setTyped(e.target.value)} aria-label="Project name to confirm" />
        </label>
        <div>
          <button type="button" className="button danger-button" disabled={typed !== project.name} onClick={() => void remove()}>
            Delete project
          </button>
        </div>
        {deleteError && <Notice kind="error">{deleteError}</Notice>}
      </section>
    </div>
  );
}
