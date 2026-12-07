/** The pre-presentation audit's fixes: bad stored data, stale data on switching, and sign-out. */
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { endSession, type SignOutClient } from "../backend";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { shown } from "../format";
import type { FixJob, IncidentEvent, Project } from "../types";
import { fakeBackend, incident, project } from "./fakeBackend";
import { go, renderApp } from "./render";

const OWNER = { session: { email: "owner@example.com" }, allowed: true, projects: [project()] };
const where = () => screen.getByTestId("where").textContent;
const FAILED = "This part could not be shown.";

/** Wrap a backend call so that the calls `when` picks wait until `release()`. */
function hold<A extends unknown[], R>(call: (...args: A) => Promise<R>, when: (...args: A) => boolean) {
  let release!: () => void;
  const gate = new Promise<void>((done) => (release = done));
  return {
    call: async (...args: A) => {
      if (when(...args)) await gate;
      return call(...args);
    },
    release: () => act(async () => release()),
  };
}

function detected(incidentId: number, details: Record<string, unknown>): IncidentEvent {
  return { id: incidentId * 10, incident_id: incidentId, step: "detected", state: "info", message: "detected", details, created_at: new Date().toISOString() };
}

function job(replay: unknown): FixJob {
  return {
    id: 7, incident_id: 1, state: "succeeded", tokens: 10, diff: null, crash_check: null, explanation: null,
    replay_result: replay as FixJob["replay_result"], started_at: null, finished_at: null, created_at: new Date().toISOString(),
  };
}

describe("one bad value does not blank the app", () => {
  let quiet: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    quiet = vi.spyOn(console, "error").mockImplementation(() => undefined); // React reports caught errors
  });
  afterEach(() => quiet.mockRestore());

  it("shows variables that are not text, and a frame with the wrong types", async () => {
    const crash = detected(1, {
      frame: { file: "shop.py", lineno: "21", function: ["f"], context_line: 42, vars: { count: 3, cart: { items: [1] }, gone: null, name: "'ann'" } },
      request: { method: "GET", path: { not: "a string" } },
    });
    renderApp(fakeBackend({ ...OWNER, incidents: [incident()], events: [crash] }), "/projects/1/incidents/1");
    expect(await screen.findByRole("cell", { name: '{"items":[1]}' })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "3" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "'ann'" })).toBeInTheDocument();
    expect(screen.getByText("42")).toBeInTheDocument();
    expect(screen.getByText('shop.py:21 in ["f"]')).toBeInTheDocument();
    expect(screen.getByText('GET {"not":"a string"}')).toBeInTheDocument();
    expect(screen.queryByText(FAILED)).not.toBeInTheDocument();
  });

  it("shows a malformed replay instead of throwing", async () => {
    const replay = { verdict: 5, summary: { odd: true }, before: null, after: "boom" };
    renderApp(fakeBackend({ ...OWNER, incidents: [incident()], jobs: [job(replay)] }), "/projects/1/incidents/1");
    expect(await screen.findByRole("heading", { name: "Replay" })).toBeInTheDocument();
    expect(screen.getByText("boom")).toBeInTheDocument();
    expect(screen.queryByText(FAILED)).not.toBeInTheDocument();
  });

  it.each([["a string", "garbage"], ["a list", [1, 2]], ["empty", {}]])("survives a replay that is %s", async (_, replay) => {
    renderApp(fakeBackend({ ...OWNER, incidents: [incident()], jobs: [job(replay)] }), "/projects/1/incidents/1");
    expect(await screen.findByText(/Fix job 7/)).toBeInTheDocument();
    expect(screen.queryByText(FAILED)).not.toBeInTheDocument();
  });

  it("survives crash details that are not an object at all", async () => {
    const odd: IncidentEvent = { ...detected(1, {}), details: "nonsense" as unknown as Record<string, unknown> };
    renderApp(fakeBackend({ ...OWNER, incidents: [incident()], events: [odd] }), "/projects/1/incidents/1");
    expect(await screen.findByRole("heading", { name: "Crash" })).toBeInTheDocument();
    expect(screen.queryByText(FAILED)).not.toBeInTheDocument();
  });

  it("keeps the header and sign-out working when a page does throw", async () => {
    const broken = project({ name: { not: "text" } as unknown as Project["name"] });
    const backend = fakeBackend({ ...OWNER, projects: [broken] });
    renderApp(backend, "/");
    expect(await screen.findByText(FAILED)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Projects" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(where()).toBe("/sign-in"));
  });

  it("gives a failed page another try at a new address", () => {
    function Page({ explode }: { explode: boolean }) {
      if (explode) throw new Error("bad value");
      return <p>fine</p>;
    }
    const { rerender } = render(<ErrorBoundary resetKey="/a"><Page explode /></ErrorBoundary>);
    expect(screen.getByText(FAILED)).toBeInTheDocument();
    rerender(<ErrorBoundary resetKey="/b"><Page explode={false} /></ErrorBoundary>);
    expect(screen.getByText("fine")).toBeInTheDocument();
  });

  it("turns any stored value into text", () => {
    expect(shown("x")).toBe("x");
    expect(shown(undefined)).toBe("");
    expect(shown(null)).toBe("");
    expect(shown(0)).toBe("0");
    expect(shown({ a: [1] })).toBe('{"a":[1]}');
    const loop: Record<string, unknown> = {};
    loop.self = loop;
    expect(shown(loop)).toBe("[object Object]");
    expect(shown(10n)).toBe("10");
  });
});

describe("no stale data when switching", () => {
  const TWO = { ...OWNER, projects: [project(), project({ id: 2, name: "other" })] };

  it("never shows project 1's name under project 2", async () => {
    const backend = fakeBackend({ ...TWO, incidents: [incident()] });
    const slow = hold(backend.project.bind(backend), (id) => id === 2);
    backend.project = slow.call;
    renderApp(backend, "/projects/1");
    expect(await screen.findByRole("heading", { name: "bookstore" })).toBeInTheDocument();
    await go("/projects/2");
    expect(screen.queryByRole("heading", { name: "bookstore" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Open incidents" })).not.toBeInTheDocument();
    expect(screen.getByText("Loading…")).toBeInTheDocument();
    await slow.release();
    expect(await screen.findByRole("heading", { name: "other" })).toBeInTheDocument();
    const openCard = (await screen.findByRole("heading", { name: "Open incidents" })).parentElement!;
    await waitFor(() => expect(within(openCard).getByText("0")).toBeInTheDocument());
  });

  it("ignores a late answer for the project that was left", async () => {
    const backend = fakeBackend(TWO);
    const slow = hold(backend.project.bind(backend), (id) => id === 1);
    backend.project = slow.call;
    renderApp(backend, "/projects/1");
    await go("/projects/2");
    expect(await screen.findByRole("heading", { name: "other" })).toBeInTheDocument();
    await slow.release();
    expect(screen.getByRole("heading", { name: "other" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "bookstore" })).not.toBeInTheDocument();
  });

  it("never shows incident 1's crash under incident 2", async () => {
    const crash = detected(1, { frame: { file: "a.py", lineno: 1, function: "f", context_line: "return DISCOUNTS[code]" } });
    const backend = fakeBackend({
      ...OWNER,
      incidents: [incident(), incident({ id: 2, exception_type: "IndexError" })],
      events: [crash],
      jobs: [job({ verdict: "fixed", summary: "ok", before: { status: 500 }, after: { status: 200 } })],
    });
    const slow = hold(backend.incident.bind(backend), (id) => id === 2);
    backend.incident = slow.call;
    renderApp(backend, "/projects/1/incidents/1");
    expect(await screen.findByText("return DISCOUNTS[code]")).toBeInTheDocument();
    await go("/projects/1/incidents/2");
    expect(screen.queryByRole("heading", { name: "KeyError" })).not.toBeInTheDocument();
    expect(screen.queryByText("return DISCOUNTS[code]")).not.toBeInTheDocument();
    await slow.release();
    expect(await screen.findByRole("heading", { name: "IndexError" })).toBeInTheDocument();
    expect(screen.queryByText("return DISCOUNTS[code]")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Replay" })).not.toBeInTheDocument();
  });
});

describe("sign-out really signs out", () => {
  it("still ends on the sign-in page when the server cannot be reached", async () => {
    const backend = fakeBackend({ ...OWNER, failSignOut: true });
    renderApp(backend, "/");
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(where()).toBe("/sign-in"));
    expect(backend.calls).toEqual(expect.arrayContaining(["auth.signOut:global", "auth.signOut:local"]));
    expect(backend.state.session).toBeNull();
  });

  it("signs out only once when the server answers", async () => {
    const backend = fakeBackend(OWNER);
    renderApp(backend, "/");
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(where()).toBe("/sign-in"));
    expect(backend.calls.filter((c) => c.startsWith("auth."))).toEqual(["auth.signOut:global"]);
  });

  it("falls back to a local sign-out when the server call throws, and never throws itself", async () => {
    const scopes: string[] = [];
    const auth: SignOutClient = {
      async signOut(options) {
        scopes.push(options?.scope ?? "global");
        throw new Error("network down");
      },
    };
    await expect(endSession(auth)).resolves.toBeUndefined();
    expect(scopes).toEqual(["global", "local"]);
  });
});
