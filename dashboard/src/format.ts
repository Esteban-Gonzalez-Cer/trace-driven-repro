import type { EventState, IncidentStatus, Project, ProjectStatus } from "./types";

export const DAILY_FIX_CAP = 10; // the backend's max_fixes_per_day (src/tracerepro/live/incidents.py)

export const STATUS_LABEL: Record<IncidentStatus, string> = {
  new: "New",
  fixing: "AI fixing",
  fixed_preview: "Fixed in preview",
  pr_opened: "Draft PR opened",
  not_fixed: "Not fixed",
};

export const STATUS_TONE: Record<IncidentStatus, "info" | "busy" | "ok" | "bad"> = {
  new: "info",
  fixing: "busy",
  fixed_preview: "ok",
  pr_opened: "ok",
  not_fixed: "bad",
};

export const STEP_LABEL: Record<string, string> = {
  detected: "Crash detected",
  fix: "Fix",
  build_image: "Build the app at the release",
  baseline: "The app's tests before the fix",
  ai_fix: "AI fix (Pipeline B2)",
  sandbox_tests: "The app's tests with the fix",
  replay: "Replay the crashing request",
  publish: "Draft pull request",
};

export const STATE_TONE: Record<EventState, "info" | "busy" | "ok" | "bad" | "muted"> = {
  started: "busy",
  succeeded: "ok",
  failed: "bad",
  skipped: "muted",
  info: "info",
};

export function ago(iso: string, now: number = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

export function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function startOfUtcDay(now: Date = new Date()): string {
  return new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate())).toISOString();
}

/** A pull-request link only if it is a plain https GitHub address (the database checks too). */
export function safePrUrl(url: string | null): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    const plain = parsed.protocol === "https:" && parsed.host === "github.com" && !parsed.username && !parsed.password;
    return plain ? parsed.href : null;
  } catch {
    return null;
  }
}

export const PROJECT_LABEL: Record<ProjectStatus, string> = {
  checking: "Checking…",
  ready: "Ready",
  error: "Needs attention",
};

export const PROJECT_TONE: Record<ProjectStatus, "busy" | "ok" | "bad"> = {
  checking: "busy",
  ready: "ok",
  error: "bad",
};

/** The address the project's Sentry SDK sends crashes to (the public receiver, C2). */
export function dsnFor(supabaseUrl: string, project: Pick<Project, "id" | "dsn_key">): string {
  const base = new URL(supabaseUrl);
  return `${base.protocol}//${project.dsn_key}@${base.host}/functions/v1/ingest/${project.id}`;
}

/** The GitHub App's install page, where the owner picks its repositories. */
export function appInstallUrl(slug: string | null): string | null {
  return slug && /^[a-z0-9][a-z0-9-]{0,33}$/.test(slug) ? `https://github.com/apps/${slug}/installations/new` : null;
}

/** A link to a repository on GitHub, only for a plain owner/name. */
export function repoUrl(fullName: string | undefined): string | null {
  return fullName && /^[A-Za-z0-9-]{1,39}\/[A-Za-z0-9._-]{1,100}$/.test(fullName) ? `https://github.com/${fullName}` : null;
}

/** The setup lines for the project's app (Render, Railway and Vercel name the commit). */
export function setupSnippet(dsn: string): string {
  return [
    "import os",
    "import sentry_sdk",
    "",
    "sentry_sdk.init(",
    `    dsn="${dsn}",`,
    '    release=os.environ.get("RENDER_GIT_COMMIT") or os.environ.get("RAILWAY_GIT_COMMIT_SHA")',
    '    or os.environ.get("VERCEL_GIT_COMMIT_SHA") or os.environ.get("GIT_COMMIT_SHA"),',
    ")",
  ].join("\n");
}

/** A plain object (not null, not an array): what a JSON object from a crashed app should be. */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Any stored value as text that is safe to put on the page. Crash reports come from the apps that
 * crashed, so a field meant to be a string can be a number, an object or missing; React would refuse
 * to draw an object, and `.trim()` on a number would throw.
 */
export function shown(value: unknown): string {
  if (typeof value === "string") return value;
  if (value === undefined || value === null) return "";
  try {
    return JSON.stringify(value) ?? String(value);
  } catch {
    return String(value);
  }
}
