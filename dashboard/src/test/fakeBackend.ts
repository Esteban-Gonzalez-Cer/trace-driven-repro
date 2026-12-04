/** A Backend in memory: the pages under test talk to this, never to Supabase. */
import type { Backend } from "../backend";
import type { AuthEvent, CommandName, CommandRow, FixJob, Incident, IncidentEvent, SessionInfo, UptimeCheck } from "../types";

type Listener = (event: AuthEvent, session: SessionInfo | null) => void;

export interface FakeState {
  session: SessionInfo | null;
  allowed: boolean;
  incidents: Incident[];
  events: IncidentEvent[];
  jobs: FixJob[];
  uptime: UptimeCheck[];
  fixesToday: number;
  commands: (CommandRow & { args: Record<string, number> })[];
  answerCommands: boolean;
}

export interface FakeBackend extends Backend {
  state: FakeState;
  emitAuth(event: AuthEvent, session: SessionInfo | null): void;
  pushEvent(event: IncidentEvent): void;
  calls: string[];
}

export function incident(over: Partial<Incident> = {}): Incident {
  return {
    id: 1,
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
    incidents: [],
    events: [],
    jobs: [],
    uptime: [],
    fixesToday: 0,
    commands: [],
    answerCommands: true,
    ...over,
  };
  const listeners = new Set<Listener>();
  const watchers = new Map<number, Set<(event: IncidentEvent) => void>>();
  const calls: string[] = [];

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
      backend.emitAuth("SIGNED_OUT", null);
    },

    async incidents() {
      return [...state.incidents];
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
    async uptime(limit) {
      return state.uptime.slice(-limit);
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
      if (row && state.answerCommands) {
        row.result = `${row.name}: ok`;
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
