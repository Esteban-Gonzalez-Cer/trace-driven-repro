/**
 * Everything the dashboard asks of Supabase, in one place. Pages use the `Backend` interface, so
 * tests give them a fake. Reads and writes (dashboard commands, and the columns of a project a
 * person types) go through row-level security as the signed-in user: the page holds only the
 * publishable key, and what anyone sees or changes is decided by the database
 * (supabase/migrations), not here.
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
  Project,
  ProjectInput,
  Provider,
  Repo,
  SessionInfo,
  UptimeCheck,
} from "./types";

/** Public settings the pages need: where crash reports go, and the GitHub App's page. */
export interface Settings {
  supabaseUrl: string;
  appSlug: string | null;
}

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

  settings: Settings;
  projects(): Promise<Project[]>;
  project(id: number): Promise<Project | null>;
  repos(): Promise<Repo[]>;
  createProject(repoId: number, input: ProjectInput): Promise<number>;
  updateProject(id: number, input: Partial<ProjectInput>): Promise<void>;
  deleteProject(id: number): Promise<void>;
  rotateKey(id: number): Promise<void>;
  watchProjects(callback: () => void): () => void;

  incidents(projectId?: number): Promise<Incident[]>;
  incident(id: number): Promise<Incident | null>;
  events(incidentId: number): Promise<IncidentEvent[]>;
  latestJob(incidentId: number): Promise<FixJob | null>;
  uptime(projectId: number, limit: number): Promise<UptimeCheck[]>;
  fixesSince(iso: string): Promise<number>;
  sendCommand(name: CommandName, args?: Record<string, number>): Promise<number>;
  command(id: number): Promise<CommandRow | null>;
  watchIncidents(callback: () => void): () => void;
  watchEvents(incidentId: number, callback: (event: IncidentEvent) => void): () => void;
}

const INCIDENT_COLUMNS =
  "id,project_id,fingerprint,exception_type,message,file,function,status,event_count,first_seen," +
  "last_seen,release_sha,pr_url";
const PROJECT_COLUMNS =
  "id,name,repo_id,branch,python_version,lock_file,server_kind,app_module,health_path,public_url," +
  "status,status_message,dsn_key,checked_at,created_at,repo:github_repos(full_name,private,default_branch)";
const REPO_COLUMNS = "repo_id,full_name,owner,private,default_branch";

/** A database refusal in plain words (the form checks first, so these are rare). */
function plain(message: string): string {
  if (/duplicate key.*repo_id/.test(message)) return "this repository already has a project";
  if (/at most 20 projects/.test(message)) return "at most 20 projects";
  if (/violates check constraint/.test(message)) return "a field has a value the database refuses";
  if (/violates foreign key/.test(message)) return "the repository is no longer linked: sync again";
  return message;
}
const JOB_COLUMNS =
  "id,incident_id,state,tokens,diff,crash_check,explanation,replay_result,started_at,finished_at," +
  "created_at";

/** The part of Supabase's auth client that signing out needs (the tests give a fake one). */
export interface SignOutClient {
  signOut(options?: { scope?: "global" | "local" }): Promise<{ error: { message: string } | null }>;
}

/**
 * Sign out, and make sure this browser forgets the session even when that fails.
 *
 * The normal sign-out asks Supabase's server to end the session everywhere. If that request fails
 * (offline, server error), supabase-js keeps the session stored in the browser, so a reload would
 * still be signed in. Then a local sign-out removes the stored session without needing the server.
 */
export async function endSession(auth: SignOutClient): Promise<void> {
  let failed: boolean;
  try {
    failed = (await auth.signOut()).error !== null;
  } catch {
    failed = true;
  }
  if (!failed) return;
  try {
    // supabase-js removes the stored session before it tries the server here, so an error that
    // comes back is only about the server and the browser is signed out regardless.
    await auth.signOut({ scope: "local" });
  } catch {
    // Same: the stored session is already gone by the time anything can throw.
  }
}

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
      await db.removeAllChannels().catch(() => undefined); // live updates; must not block signing out
      await endSession(db.auth);
    },

    settings: { supabaseUrl: config.url, appSlug: config.appSlug },
    async projects() {
      return check(await db.from("projects").select(PROJECT_COLUMNS).order("id").limit(100)) as unknown as Project[];
    },
    async project(id) {
      return check(await db.from("projects").select(PROJECT_COLUMNS).eq("id", id).maybeSingle()) as unknown as Project | null;
    },
    async repos() {
      return check(await db.from("github_repos").select(REPO_COLUMNS).order("full_name").limit(500)) as Repo[];
    },
    async createProject(repoId, input) {
      const reply = await db.from("projects").insert({ ...input, repo_id: repoId }).select("id").single();
      if (reply.error) throw new Error(plain(reply.error.message));
      return (reply.data as { id: number }).id;
    },
    async updateProject(id, input) {
      const reply = await db.from("projects").update(input).eq("id", id);
      if (reply.error) throw new Error(plain(reply.error.message));
    },
    async deleteProject(id) {
      const reply = await db.from("projects").delete().eq("id", id);
      if (reply.error) throw new Error(plain(reply.error.message));
    },
    async rotateKey(id) {
      check(await db.rpc("rotate_dsn_key", { p_project: id }));
    },
    watchProjects(callback) {
      const channel = db
        .channel(`projects-${crypto.randomUUID()}`)
        .on("postgres_changes", { event: "*", schema: "public", table: "projects" }, () => callback())
        .subscribe();
      return () => void db.removeChannel(channel);
    },

    async incidents(projectId) {
      let query = db.from("incidents").select(INCIDENT_COLUMNS);
      if (projectId !== undefined) query = query.eq("project_id", projectId);
      return check(await query.order("last_seen", { ascending: false }).limit(200)) as unknown as Incident[];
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
    async uptime(projectId, limit) {
      const rows = check(
        await db
          .from("uptime_checks")
          .select("*")
          .eq("project_id", projectId)
          .order("checked_at", { ascending: false })
          .limit(limit),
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
