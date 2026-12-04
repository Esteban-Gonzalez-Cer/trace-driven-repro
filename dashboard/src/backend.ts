/**
 * Everything the dashboard asks of Supabase, in one place. Pages use the `Backend` interface, so
 * tests give them a fake. Reads and the one write (a dashboard command) go through row-level
 * security as the signed-in user: the page holds only the publishable key, and what anyone
 * sees is decided by the database (supabase/migrations), not here.
 */
import { createClient, type SupabaseClient } from "@supabase/supabase-js";

import type { Config } from "./config";
import type {
  AuthEvent,
  CommandName,
  CommandRow,
  FixJob,
  Incident,
  IncidentEvent,
  Provider,
  SessionInfo,
  UptimeCheck,
} from "./types";

export interface Backend {
  session(): Promise<SessionInfo | null>;
  onAuthChange(callback: (event: AuthEvent, session: SessionInfo | null) => void): () => void;
  isAllowed(): Promise<boolean>;
  signIn(email: string, password: string): Promise<string | null>;
  signUp(email: string, password: string): Promise<string | null>;
  signInWith(provider: Provider): Promise<string | null>;
  sendReset(email: string): Promise<string | null>;
  updatePassword(password: string): Promise<string | null>;
  signOut(): Promise<void>;

  incidents(): Promise<Incident[]>;
  incident(id: number): Promise<Incident | null>;
  events(incidentId: number): Promise<IncidentEvent[]>;
  latestJob(incidentId: number): Promise<FixJob | null>;
  uptime(limit: number): Promise<UptimeCheck[]>;
  fixesSince(iso: string): Promise<number>;
  sendCommand(name: CommandName, args?: Record<string, number>): Promise<number>;
  command(id: number): Promise<CommandRow | null>;
  watchIncidents(callback: () => void): () => void;
  watchEvents(incidentId: number, callback: (event: IncidentEvent) => void): () => void;
}

const INCIDENT_COLUMNS =
  "id,fingerprint,exception_type,message,file,function,status,event_count,first_seen,last_seen," +
  "release_sha,pr_url";
const JOB_COLUMNS =
  "id,incident_id,state,tokens,diff,crash_check,explanation,replay_result,started_at,finished_at," +
  "created_at";

function check<T>(reply: { data: T; error: { message: string } | null }): T {
  if (reply.error) throw new Error(reply.error.message);
  return reply.data;
}

function info(session: { user: { email?: string } } | null): SessionInfo | null {
  return session ? { email: session.user.email ?? "" } : null;
}

/** Where Supabase sends the browser back to: this page only (and only if listed in Supabase). */
function home(path = "/"): string {
  return `${window.location.origin}${path}`;
}

export function supabaseBackend(config: Config): Backend {
  const db: SupabaseClient = createClient(config.url, config.key, {
    auth: { flowType: "pkce", persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
  });
  const message = (error: { message: string } | null) => (error ? error.message : null);

  return {
    async session() {
      const reply = await db.auth.getSession();
      if (reply.error) throw new Error(reply.error.message);
      return info(reply.data.session);
    },
    onAuthChange(callback) {
      const { data } = db.auth.onAuthStateChange((event, session) => {
        const known: AuthEvent[] = ["SIGNED_IN", "SIGNED_OUT", "PASSWORD_RECOVERY"];
        callback(known.includes(event as AuthEvent) ? (event as AuthEvent) : "OTHER", info(session));
      });
      return () => data.subscription.unsubscribe();
    },
    async isAllowed() {
      return check(await db.rpc("is_allowed")) === true;
    },
    async signIn(email, password) {
      return message((await db.auth.signInWithPassword({ email, password })).error);
    },
    async signUp(email, password) {
      const reply = await db.auth.signUp({ email, password, options: { emailRedirectTo: home() } });
      return message(reply.error);
    },
    async signInWith(provider) {
      const reply = await db.auth.signInWithOAuth({ provider, options: { redirectTo: home() } });
      return message(reply.error);
    },
    async sendReset(email) {
      return message((await db.auth.resetPasswordForEmail(email, { redirectTo: home("/reset") })).error);
    },
    async updatePassword(password) {
      return message((await db.auth.updateUser({ password })).error);
    },
    async signOut() {
      await db.removeAllChannels();
      await db.auth.signOut();
    },

    async incidents() {
      return check(
        await db.from("incidents").select(INCIDENT_COLUMNS).order("last_seen", { ascending: false }).limit(200),
      ) as unknown as Incident[];
    },
    async incident(id) {
      return check(await db.from("incidents").select(INCIDENT_COLUMNS).eq("id", id).maybeSingle()) as Incident | null;
    },
    async events(incidentId) {
      return check(
        await db.from("incident_events").select("*").eq("incident_id", incidentId).order("id").limit(500),
      ) as IncidentEvent[];
    },
    async latestJob(incidentId) {
      return check(
        await db
          .from("fix_jobs")
          .select(JOB_COLUMNS)
          .eq("incident_id", incidentId)
          .order("created_at", { ascending: false })
          .limit(1)
          .maybeSingle(),
      ) as FixJob | null;
    },
    async uptime(limit) {
      const rows = check(
        await db.from("uptime_checks").select("*").order("checked_at", { ascending: false }).limit(limit),
      ) as UptimeCheck[];
      return rows.reverse();
    },
    async fixesSince(iso) {
      const reply = await db.from("fix_jobs").select("id", { count: "exact", head: true }).gte("created_at", iso);
      check(reply);
      return reply.count ?? 0;
    },
    async sendCommand(name, args = {}) {
      const row = check(await db.from("commands").insert({ name, args }).select("id").single()) as { id: number };
      return row.id;
    },
    async command(id) {
      return check(
        await db.from("commands").select("id,name,result,handled_at").eq("id", id).maybeSingle(),
      ) as CommandRow | null;
    },
    watchIncidents(callback) {
      const channel = db
        .channel(`incidents-${crypto.randomUUID()}`)
        .on("postgres_changes", { event: "*", schema: "public", table: "incidents" }, () => callback())
        .subscribe();
      return () => void db.removeChannel(channel);
    },
    watchEvents(incidentId, callback) {
      const channel = db
        .channel(`events-${incidentId}-${crypto.randomUUID()}`)
        .on(
          "postgres_changes",
          { event: "INSERT", schema: "public", table: "incident_events", filter: `incident_id=eq.${incidentId}` },
          (change) => callback(change.new as IncidentEvent),
        )
        .subscribe();
      return () => void db.removeChannel(channel);
    },
  };
}
