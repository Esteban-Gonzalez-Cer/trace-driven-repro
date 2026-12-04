/**
 * Made-up data for looking at the pages with no Supabase project: `npm run dev:sample`.
 * Development only: main.tsx loads this behind `import.meta.env.DEV`, so a production build
 * leaves it out (the build is checked for that).
 */
import type { FixJob, IncidentEvent, UptimeCheck } from "../types";
import { fakeBackend, incident, project, repo, type FakeBackend } from "./fakeBackend";

const minutesAgo = (m: number) => new Date(Date.now() - m * 60_000).toISOString();

function uptime(): UptimeCheck[] {
  return Array.from({ length: 90 }, (_, i) => {
    const ok = !(i >= 52 && i <= 54);
    return {
      id: i + 1,
      project_id: 1,
      checked_at: new Date(Date.now() - (90 - i) * 10_000).toISOString(),
      ok,
      status_code: ok ? 200 : null,
      latency_ms: ok ? 9 + Math.round(6 * Math.abs(Math.sin(i / 5))) + (i % 17 === 0 ? 25 : 0) : null,
      error: ok ? null : "ConnectError",
    };
  });
}

function step(id: number, stepName: string, state: IncidentEvent["state"], message: string, m: number,
  details: Record<string, unknown> = {}): IncidentEvent {
  return { id, incident_id: 1, step: stepName, state, message, details, created_at: minutesAgo(m) };
}

const EVENTS: IncidentEvent[] = [
  step(1, "detected", "info", "KeyError in bookstore/pricing.py:discount_for", 14, {
    exception: "KeyError",
    message: "'bookworm15'",
    frame: {
      file: "bookstore/pricing.py",
      function: "discount_for",
      lineno: 21,
      context_line: "    percent = DISCOUNT_CODES[code]",
      vars: { code: "'bookworm15'", subtotal: "Decimal('42.50')" },
    },
    request: { method: "POST", path: "/carts/3/discount" },
    release: "e68b4290c1d2",
  }),
  step(2, "build_image", "succeeded", "Built the app at release e68b4290c1d2", 13),
  step(3, "baseline", "succeeded", "29 of the app's tests pass before the fix", 12),
  step(4, "ai_fix", "succeeded", "Pipeline B2 proposed a patch (1 file)", 9),
  step(5, "sandbox_tests", "succeeded", "29 of 29 tests still pass with the fix", 8),
  step(6, "replay", "succeeded", "fixed: 500 before, 200 after", 7),
  step(7, "publish", "succeeded", "Opened a draft pull request", 6),
];

const JOB: FixJob = {
  id: 4,
  incident_id: 1,
  state: "succeeded",
  tokens: 248_310,
  diff: [
    "--- a/bookstore/pricing.py",
    "+++ b/bookstore/pricing.py",
    "@@ -18,7 +18,7 @@ def discount_for(code: str, subtotal: Decimal) -> Decimal:",
    '     """The discount a code gives on a subtotal."""',
    "     if not code:",
    "         return Decimal(0)",
    "-    percent = DISCOUNT_CODES[code]",
    "+    percent = DISCOUNT_CODES[code.strip().upper()]",
    "     return (subtotal * percent / 100).quantize(CENT)",
    "",
  ].join("\n"),
  crash_check: [
    "def test_a_lowercase_code_still_applies(client):",
    '    cart = client.post("/carts").json()["id"]',
    '    reply = client.post(f"/carts/{cart}/discount", json={"code": "bookworm15"})',
    "    assert reply.status_code == 200",
  ].join("\n"),
  explanation:
    "Codes are stored in upper case, but the code from the request is used as typed, so a " +
    "lowercase code is not found. Normalising the code before the lookup fixes it.",
  replay_result: {
    verdict: "fixed",
    summary: "The request that crashed now succeeds on the fixed app.",
    before: { status: 500, body: "Internal Server Error", error: null },
    after: { status: 200, body: '{"cart": 3, "percent": 15, "total": "36.13"}', error: null },
  },
  started_at: minutesAgo(12),
  finished_at: minutesAgo(6),
  created_at: minutesAgo(13),
};

const NOT_CONNECTED = "this is sample data, not connected to Supabase (npm run dev uses your project)";

export function sampleBackend(): FakeBackend {
  const backend = fakeBackend({
    session: { email: "owner@example.com" },
    allowed: true,
    projects: [
      project(),
      project({ id: 2, name: "notes-api", repo_id: 78, status: "error", app_module: "notes.app:app", server_kind: "wsgi",
        public_url: "https://notes.example.com", status_message: "requirements.lock must pin gunicorn",
        repo: { full_name: "owner/notes-api", private: true, default_branch: "main" } }),
    ],
    repos: [repo(), repo({ repo_id: 78, full_name: "owner/notes-api", private: true }), repo({ repo_id: 79, full_name: "owner/blog" })],
    uptime: uptime(),
    fixesToday: 2,
    events: EVENTS,
    jobs: [JOB],
    incidents: [
      incident({ id: 1, status: "pr_opened", event_count: 4, message: "'bookworm15'", first_seen: minutesAgo(14),
        last_seen: minutesAgo(3), pr_url: "https://github.com/Esteban-Gonzalez-Cer/bookstore-demo/pull/2",
        exception_type: "KeyError", file: "bookstore/pricing.py", function: "discount_for" }),
      incident({ id: 2, status: "fixing", event_count: 2, exception_type: "AttributeError",
        message: "'NoneType' object has no attribute 'lower'", file: "bookstore/search.py", function: "score",
        first_seen: minutesAgo(5), last_seen: minutesAgo(1), fingerprint: "AttributeError@bookstore/search.py:score" }),
      incident({ id: 3, status: "not_fixed", event_count: 1, exception_type: "IndexError",
        message: "list index out of range", file: "bookstore/orders.py", function: "page_of",
        first_seen: minutesAgo(40), last_seen: minutesAgo(40), fingerprint: "IndexError@bookstore/orders.py:page_of" }),
    ],
  });
  // Sign-in, sign-up and reset must not pretend to work: no email or provider is ever reached.
  backend.signInWith = async () => NOT_CONNECTED;
  backend.signUp = async () => NOT_CONNECTED;
  backend.sendReset = async () => NOT_CONNECTED;
  backend.signIn = async () => NOT_CONNECTED;
  return backend;
}
