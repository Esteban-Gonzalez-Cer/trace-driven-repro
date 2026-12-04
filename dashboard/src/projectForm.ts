/**
 * A project's settings as typed, checked with the database's own rules
 * (supabase/migrations/20261205000000_projects.sql), so a mistake shows next to its field.
 */
import type { ProjectInput, Repo } from "./types";

export const PYTHON_VERSIONS = ["3.10", "3.11", "3.12", "3.13"];

export type FieldErrors = Partial<Record<keyof ProjectInput, string>>;

const NAME = /^[A-Za-z0-9][A-Za-z0-9 ._-]{0,59}$/;
const BRANCH = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$/;
const LOCK = /^[A-Za-z0-9_][A-Za-z0-9._/-]{0,199}$/;
const MODULE = /^[A-Za-z_][A-Za-z0-9_]{0,59}(\.[A-Za-z_][A-Za-z0-9_]{0,59}){0,5}:[A-Za-z_][A-Za-z0-9_]{0,59}$/;
const HEALTH = /^\/[A-Za-z0-9._~/-]{0,199}$/;
const URL_RE = /^https:\/\/([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;

export function defaults(repo: Repo): ProjectInput {
  return {
    name: (repo.full_name.split("/")[1] ?? repo.full_name).slice(0, 60),
    branch: repo.default_branch,
    python_version: "3.12",
    lock_file: "requirements.lock",
    server_kind: "asgi",
    app_module: "",
    health_path: "/health",
    public_url: "",
  };
}

/** Trimmed, and the address lower-cased without a trailing slash. */
export function normalize(input: ProjectInput): ProjectInput {
  const url = input.public_url.trim().replace(/\/+$/, "");
  return {
    name: input.name.trim(),
    branch: input.branch.trim(),
    python_version: input.python_version,
    lock_file: input.lock_file.trim(),
    server_kind: input.server_kind,
    app_module: input.app_module.trim(),
    health_path: input.health_path.trim(),
    public_url: url.toLowerCase(),
  };
}

export function validate(input: ProjectInput): FieldErrors {
  const errors: FieldErrors = {};
  if (!NAME.test(input.name)) errors.name = "Letters, digits, spaces, dots, dashes; up to 60.";
  if (!BRANCH.test(input.branch) || /\.\.|\/\/|\/$|\.lock$/.test(input.branch)) errors.branch = "Not a branch name.";
  if (!PYTHON_VERSIONS.includes(input.python_version)) errors.python_version = "Python 3.10 to 3.13.";
  if (!LOCK.test(input.lock_file) || /\.\.|\/\/|\/$/.test(input.lock_file)) {
    errors.lock_file = "A path inside the repository, such as requirements.lock.";
  }
  if (input.server_kind !== "asgi" && input.server_kind !== "wsgi") errors.server_kind = "ASGI or WSGI.";
  if (!MODULE.test(input.app_module)) errors.app_module = "module:attribute, such as app.main:app.";
  if (!HEALTH.test(input.health_path) || /\.\.|\/\//.test(input.health_path)) {
    errors.health_path = "A path such as /health.";
  }
  if (!URL_RE.test(input.public_url) || input.public_url.length > 260) {
    errors.public_url = "https:// and a public host name only, such as https://myapp.onrender.com.";
  }
  return errors;
}

/** The fields that differ from `before` (an edit sends only these). */
export function changes(before: ProjectInput, after: ProjectInput): Partial<ProjectInput> {
  const out: Partial<ProjectInput> = {};
  for (const key of Object.keys(after) as (keyof ProjectInput)[]) {
    if (after[key] !== before[key]) (out as Record<string, string>)[key] = after[key];
  }
  return out;
}
