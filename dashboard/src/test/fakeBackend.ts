/** A Backend in memory: the pages under test talk to this, never to Supabase. */
import { endSession, type Backend, type SignOutClient } from "../backend";
import type {
  AuthEvent,
  CommandName,
  CommandRow,
  FixJob,
  Incident,
  IncidentEvent,
  Project,
  ProjectInput,
  Repo,
  SessionInfo,
  UptimeCheck,
} from "../types";

type Listener = (event: AuthEvent, session: SessionInfo | null) => void;

export interface FakeState {
  session: SessionInfo | null;
  allowed: boolean;
  projects: Project[];
  repos: Repo[];
  incidents: Incident[];
  events: IncidentEvent[];
  jobs: FixJob[];
  uptime: UptimeCheck[];
  fixesToday: number;
  commands: (CommandRow & { args: Record<string, number> })[];
  answerCommands: boolean;
  /** What the backend answers `sync_repos` with, and the repos it then lists. */
  syncedRepos: Repo[] | null;
  failWrites: string | null;
  /** The server cannot be reached to sign out: only a local sign-out works. */
  failSignOut: boolean;
}

export interface FakeBackend extends Backend {
  state: FakeState;
  emitAuth(event: AuthEvent, session: SessionInfo | null): void;
  pushEvent(event: IncidentEvent): void;
  calls: string[];
}

export function repo(over: Partial<Repo> = {}): Repo {
  return { repo_id: 77, full_name: "owner/bookstore-demo", owner: "owner", private: false, default_branch: "main", ...over };
}

export function project(over: Partial<Project> = {}): Project {
  return {
    id: 1,
    name: "bookstore",
    repo_id: 77,
    branch: "main",
    python_version: "3.12",
    lock_file: "requirements.lock",
    server_kind: "asgi",
    app_module: "bookstore.main:app",
    health_path: "/health",
    public_url: "https://bookstore.example.com",
    status: "ready",
    status_message: "owner/bookstore-demo@main (0123456789ab): 30 pinned packages, uvicorn found",
    dsn_key: "a".repeat(48),
    checked_at: new Date().toISOString(),
    created_at: new Date().toISOString(),
    repo: { full_name: "owner/bookstore-demo", private: false, default_branch: "main" },
    ...over,
  };
}

export function incident(over: Partial<Incident> = {}): Incident {
  return {
    id: 1,
    project_id: 1,
    fingerprint: "KeyError@bookstore/pricing.py:discount_for",
    exception_type: "KeyError",
    message: "'bookworm15'",
    file: "bookstore/pricing.py",
    function: "discount_for",
    status: "new",
    event_count: 3,
    first_seen: new Date(Date.now() - 600_000).toISOString(),
    last_seen: new Date(Date.now() - 60_000).toISOString(),
    release_sha: "0123456789abcdef0123456789abcdef01234567",
    pr_url: null,
    ...over,
  };
}

export function fakeBackend(over: Partial<FakeState> = {}): FakeBackend {
  const state: FakeState = {
    session: null,
    allowed: false,
    projects: [],
    repos: [],
    incidents: [],
    events: [],
    jobs: [],
    uptime: [],
    fixesToday: 0,
    commands: [],
    answerCommands: true,
    syncedRepos: null,
    failWrites: null,
    failSignOut: false,
    ...over,
  };
  const refuse = () => {
    if (state.failWrites) throw new Error(state.failWrites);
  };
  const listeners = new Set<Listener>();
  const watchers = new Map<number, Set<(event: IncidentEvent) => void>>();
  const calls: string[] = [];
  /** Like supabase-js: a global sign-out that fails keeps the session; a local one always clears it. */
  const auth: SignOutClient = {
    async signOut(options) {
      const scope = options?.scope ?? "global";
      calls.push(`auth.signOut:${scope}`);
      if (scope === "global" && state.failSignOut) return { error: { message: "Failed to fetch" } };
      backend.emitAuth("SIGNED_OUT", null);
      return { error: null };
    },
  };

  const backend: FakeBackend = {
    state,
    calls,
    emitAuth(event, session) {
      state.session = session;
      listeners.forEach((l) => l(event, session));
    },
    pushEvent(event) {
      state.events.push(event);
      watchers.get(event.incident_id)?.forEach((w) => w(event));
    },

    async session() {
      return state.session;
    },
    onAuthChange(callback) {
      listeners.add(callback);
      return () => listeners.delete(callback);
    },
    async isAllowed() {
      return state.session !== null && state.allowed;
    },
    async signIn(email, password) {
      calls.push(`signIn:${email}`);
      if (password !== "Right-password-1") return "Invalid login credentials";
      backend.emitAuth("SIGNED_IN", { email });
      return null;
    },
    async signUp(email) {
      calls.push(`signUp:${email}`);
      return null;
    },
    async signInWith(provider) {
      calls.push(`oauth:${provider}`);
      return null;
    },
    async sendReset(email) {
      calls.push(`reset:${email}`);
      return null;
    },
    async updatePassword() {
      calls.push("updatePassword");
      return null;
    },
    async signOut() {
      calls.push("signOut");
      // The real sign-out steps, against a fake of Supabase's auth client.
      await endSession(auth);
    },

    settings: { supabaseUrl: "https://abcdefghijklmnop.supabase.co", appSlug: "trace-driven-repro" },
    async projects() {
      return state.projects.map((p) => ({ ...p }));
    },
    async project(id) {
      const found = state.projects.find((p) => p.id === id);
      return found ? { ...found } : null;
    },
    async repos() {
      return [...state.repos];
    },
    async createProject(repoId, input: ProjectInput) {
      calls.push(`create:${repoId}`);
      refuse();
      const linked = state.repos.find((r) => r.repo_id === repoId);
      const id = Math.max(0, ...state.projects.map((p) => p.id)) + 1;
      state.projects.push(
        project({
          ...input, id, repo_id: repoId, status: "checking", status_message: "", dsn_key: "b".repeat(48),
          repo: linked ? { full_name: linked.full_name, private: linked.private, default_branch: linked.default_branch } : null,
        }),
      );
      return id;
    },
    async updateProject(id, input) {
      calls.push(`update:${id}:${Object.keys(input).sort().join(",")}`);
      refuse();
      const row = state.projects.find((p) => p.id === id);
      if (row) Object.assign(row, input, { status: "checking" });
    },
    async deleteProject(id) {
      calls.push(`delete:${id}`);
      refuse();
      state.projects = state.projects.filter((p) => p.id !== id);
    },
    async rotateKey(id) {
      calls.push(`rotate:${id}`);
      refuse();
      const row = state.projects.find((p) => p.id === id);
      if (row) row.dsn_key = "c".repeat(48);
    },
    watchProjects() {
      return () => undefined;
    },

    async incidents(projectId) {
      return state.incidents.filter((i) => projectId === undefined || i.project_id === projectId);
    },
    async incident(id) {
      return state.incidents.find((i) => i.id === id) ?? null;
    },
    async events(incidentId) {
      return state.events.filter((e) => e.incident_id === incidentId);
    },
    async latestJob(incidentId) {
      return state.jobs.filter((j) => j.incident_id === incidentId).at(-1) ?? null;
    },
    async uptime(projectId, limit) {
      return state.uptime.filter((c) => c.project_id === projectId).slice(-limit);
    },
    async fixesSince() {
      return state.fixesToday;
    },
    async sendCommand(name: CommandName, args = {}) {
      const id = state.commands.length + 1;
      state.commands.push({ id, name, args, result: null, handled_at: null });
      return id;
    },
    async command(id) {
      const row = state.commands.find((c) => c.id === id) ?? null;
      if (row && state.answerCommands && !row.handled_at) {
        row.result = `${row.name}: ok`;
        if (row.name === "sync_repos" && state.syncedRepos) {
          state.repos = state.syncedRepos;
          row.result = `${state.repos.length} repositories synced`;
        }
        row.handled_at = new Date().toISOString();
      }
      return row;
    },
    watchIncidents() {
      return () => undefined;
    },
    watchEvents(incidentId, callback) {
      const set = watchers.get(incidentId) ?? new Set();
      set.add(callback);
      watchers.set(incidentId, set);
      return () => set.delete(callback);
    },
  };
  return backend;
}
