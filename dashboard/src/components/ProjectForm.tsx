import { useState, type FormEvent } from "react";

import { Notice } from "./AuthCard";
import { PYTHON_VERSIONS, normalize, validate, type FieldErrors } from "../projectForm";
import type { ProjectInput } from "../types";

/** A project's settings; `onSubmit` returns an error to show, or null when saved. */
export function ProjectForm({
  initial,
  submitLabel,
  onSubmit,
  onCancel,
}: {
  initial: ProjectInput;
  submitLabel: string;
  onSubmit: (input: ProjectInput) => Promise<string | null>;
  onCancel?: () => void;
}) {
  const [input, setInput] = useState<ProjectInput>(initial);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (key: keyof ProjectInput) => (e: { target: { value: string } }) =>
    setInput((now) => ({ ...now, [key]: e.target.value }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    const clean = normalize(input);
    const found = validate(clean);
    setErrors(found);
    setFailure(null);
    if (Object.keys(found).length > 0) return;
    setBusy(true);
    const error = await onSubmit(clean);
    setBusy(false);
    if (error) setFailure(error);
  }

  const field = (key: keyof ProjectInput, label: string, placeholder = "") => (
    <label>
      {label}
      <input value={input[key]} onChange={set(key)} placeholder={placeholder} aria-invalid={errors[key] ? true : undefined} />
      {errors[key] && <span className="field-error">{errors[key]}</span>}
    </label>
  );

  return (
    <form className="form-grid" onSubmit={(e) => void submit(e)} noValidate>
      {field("name", "Name")}
      {field("public_url", "Server address", "https://myapp.onrender.com")}
      {field("branch", "Branch", "main")}
      <label>
        Python
        <select value={input.python_version} onChange={set("python_version")}>
          {PYTHON_VERSIONS.map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
        </select>
      </label>
      {field("lock_file", "Lock file", "requirements.lock")}
      <label>
        Server
        <select value={input.server_kind} onChange={set("server_kind")}>
          <option value="asgi">ASGI (FastAPI, Starlette, Django ASGI)</option>
          <option value="wsgi">WSGI (Flask, Django WSGI)</option>
        </select>
      </label>
      {field("app_module", "App", "app.main:app")}
      {field("health_path", "Health path", "/health")}
      {failure && (
        <div className="span-all">
          <Notice kind="error">{failure}</Notice>
        </div>
      )}
      <div className="row span-all">
        <button type="submit" className="button primary" disabled={busy}>
          {busy ? "Saving…" : submitLabel}
        </button>
        {onCancel && (
          <button type="button" className="button" onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}
