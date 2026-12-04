/**
 * Supabase Edge Function "ingest": the public crash receiver (see handler.ts for the rules).
 *
 * Deployed with JWT checking off (`verify_jwt: false` in supabase/config.jsonc): an app's
 * Sentry SDK sends its DSN key, not a Supabase token. The function reaches only its own
 * project's database, as the service role, with the key Supabase gives every function.
 */
import { type Accepted, createHandler, type Deps } from "./handler.ts";

function serviceKey(): string {
  // Newer projects expose their secret keys as JSON; older ones the service_role JWT.
  const keys = Deno.env.get("SUPABASE_SECRET_KEYS");
  if (keys) {
    try {
      const parsed = JSON.parse(keys) as Record<string, string>;
      const key = parsed.default ?? Object.values(parsed)[0];
      if (key) return key;
    } catch {
      // fall through to the older variable
    }
  }
  const legacy = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!legacy) throw new Error("no service key in the function's environment");
  return legacy;
}

export function supabaseDeps(base: string, key: string): Deps {
  const headers: Record<string, string> = { apikey: key, "content-type": "application/json" };
  if (!key.startsWith("sb_")) headers.authorization = `Bearer ${key}`; // a JWT service_role key
  const call = async (path: string, init: RequestInit = {}) => {
    const response = await fetch(`${base}/rest/v1/${path}`, { ...init, headers, redirect: "error" });
    if (!response.ok) throw new Error(`database answered ${response.status}`);
    return await response.json();
  };
  return {
    async projectKey(projectId) {
      const rows = await call(`projects?select=dsn_key&id=eq.${projectId}&limit=1`);
      const key = Array.isArray(rows) ? rows[0]?.dsn_key : null;
      return typeof key === "string" ? key : null;
    },
    async accept(projectId, event) {
      const outcome = await call("rpc/accept_raw_event", {
        method: "POST",
        body: JSON.stringify({ p_project: projectId, p_event: event }),
      });
      if (outcome !== "ok" && outcome !== "rate_limited" && outcome !== "backlog_full") {
        throw new Error("unexpected answer");
      }
      return outcome as Accepted;
    },
  };
}

const base = Deno.env.get("SUPABASE_URL");
if (!base) throw new Error("SUPABASE_URL is not set");
Deno.serve(createHandler(supabaseDeps(base.replace(/\/$/, ""), serviceKey())));
