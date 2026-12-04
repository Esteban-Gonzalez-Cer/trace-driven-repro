import type { EventState, IncidentStatus } from "./types";

export const DAILY_FIX_CAP = 5; // the backend's max_fixes_per_day (src/tracerepro/live/incidents.py)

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
