/** Rows of the S2 tables, as the dashboard reads them (supabase/migrations). */

export type IncidentStatus = "new" | "fixing" | "fixed_preview" | "pr_opened" | "not_fixed";
export type EventState = "started" | "succeeded" | "failed" | "skipped" | "info";
export type CommandName = "traffic_start" | "traffic_stop" | "retry_fix";
export type Provider = "github" | "google";

export interface Incident {
  id: number;
  fingerprint: string;
  exception_type: string;
  message: string;
  file: string | null;
  function: string | null;
  status: IncidentStatus;
  event_count: number;
  first_seen: string;
  last_seen: string;
  release_sha: string | null;
  pr_url: string | null;
}

export interface IncidentEvent {
  id: number;
  incident_id: number;
  step: string;
  state: EventState;
  message: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface ReplayReply {
  status: number | null;
  body: string;
  error: string | null;
}

export interface ReplayResult {
  verdict: "fixed" | "still_failing" | "not_reproduced" | "preview_failed";
  summary: string;
  before: ReplayReply;
  after: ReplayReply;
}

export interface FixJob {
  id: number;
  incident_id: number;
  state: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  tokens: number;
  diff: string | null;
  crash_check: string | null;
  explanation: string | null;
  replay_result: ReplayResult | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface UptimeCheck {
  id: number;
  checked_at: string;
  ok: boolean;
  status_code: number | null;
  latency_ms: number | null;
  error: string | null;
}

export interface CommandRow {
  id: number;
  name: CommandName;
  result: string | null;
  handled_at: string | null;
}

export interface SessionInfo {
  email: string;
}

export type AuthEvent = "SIGNED_IN" | "SIGNED_OUT" | "PASSWORD_RECOVERY" | "OTHER";
