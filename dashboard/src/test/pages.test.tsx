import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { FixJob, IncidentEvent, UptimeCheck } from "../types";
import { fakeBackend, incident, project } from "./fakeBackend";
import { renderApp } from "./render";

const OWNER = { session: { email: "owner@example.com" }, allowed: true, projects: [project()] };

function check(id: number, ok: boolean, latency: number): UptimeCheck {
  return { id, project_id: 1, checked_at: new Date(Date.now() - (10 - id) * 10_000).toISOString(), ok, status_code: ok ? 200 : 500, latency_ms: latency, error: ok ? null : "HTTP 500" };
}

function event(id: number, step: string, state: IncidentEvent["state"], details: Record<string, unknown> = {}): IncidentEvent {
  return { id, incident_id: 1, step, state, message: `${step} ${state}`, details, created_at: new Date().toISOString() };
}

const DETECTED = event(1, "detected", "info", {
  exception: "KeyError",
  message: "'bookworm15'",
  frame: {
    file: "bookstore/pricing.py",
    function: "discount_for",
    lineno: 21,
    context_line: "    return DISCOUNTS[code]",
    vars: { code: "'bookworm15'" },
  },
  request: { method: "POST", path: "/carts/1/discount" },
  release: "0123456789ab",
});

const JOB: FixJob = {
  id: 7,
  incident_id: 1,
  state: "succeeded",
  tokens: 123456,
  diff: "--- a/bookstore/pricing.py\n+++ b/bookstore/pricing.py\n@@ -20 +20 @@\n-    return DISCOUNTS[code]\n+    return DISCOUNTS[code.upper()]\n",
  crash_check: "def test_lowercase_code():\n    assert discount_for('bookworm15') == 15\n",
  explanation: "<img src=x onerror=alert(1)> The code was looked up without upper-casing.",
  replay_result: {
    verdict: "fixed",
    summary: "The crashing request now succeeds.",
    before: { status: 500, body: "Internal Server Error", error: null },
    after: { status: 200, body: '{"percent": 15}', error: null },
  },
  started_at: null,
  finished_at: null,
  created_at: new Date().toISOString(),
};

describe("project overview", () => {
  it("shows uptime, open incidents and fixes against the cap", async () => {
    const backend = fakeBackend({
      ...OWNER,
      uptime: [check(1, true, 12), check(2, false, 40), check(3, true, 15)],
      incidents: [incident(), incident({ id: 2, status: "pr_opened", exception_type: "IndexError" })],
      fixesToday: 2,
    });
    renderApp(backend, "/projects/1");
    expect(await screen.findByRole("img", { name: "2 of 3 health checks were up" })).toBeInTheDocument();
    const openCard = screen.getByRole("heading", { name: "Open incidents" }).parentElement!;
    await waitFor(() => expect(within(openCard).getByText("1")).toBeInTheDocument());
    const fixCard = screen.getByRole("heading", { name: "AI fixes today" }).parentElement!;
    await waitFor(() => expect(fixCard).toHaveTextContent("2 / 10"));
  });

  it("sends a traffic command for the demo app and shows the backend's answer", async () => {
    const backend = fakeBackend(OWNER);
    renderApp(backend, "/projects/1");
    await userEvent.click(await screen.findByRole("button", { name: "Start traffic" }));
    expect(await screen.findByText("traffic_start: ok")).toBeInTheDocument();
    expect(backend.state.commands).toMatchObject([{ name: "traffic_start", args: { project_id: 1 } }]);
  });

  it("offers no traffic simulator for any other app", async () => {
    const other = project({ repo: { full_name: "owner/shop", private: false, default_branch: "main" } });
    renderApp(fakeBackend({ ...OWNER, projects: [other] }), "/projects/1");
    await screen.findByRole("heading", { name: "Open incidents" });
    expect(screen.queryByRole("button", { name: "Start traffic" })).not.toBeInTheDocument();
  });

  it("shows only the project's own incidents", async () => {
    const backend = fakeBackend({
      ...OWNER,
      projects: [project(), project({ id: 2, name: "other" })],
      incidents: [incident(), incident({ id: 2, project_id: 2, exception_type: "IndexError" })],
    });
    renderApp(backend, "/projects/1/incidents");
    const table = await screen.findByRole("table");
    expect(await within(table).findByText("KeyError")).toBeInTheDocument();
    expect(within(table).queryByText("IndexError")).not.toBeInTheDocument();
  });
});

describe("incidents", () => {
  it("lists incidents with their status", async () => {
    const backend = fakeBackend({ ...OWNER, incidents: [incident(), incident({ id: 2, status: "not_fixed", exception_type: "IndexError" })] });
    renderApp(backend, "/projects/1/incidents");
    const table = await screen.findByRole("table");
    expect(await within(table).findByText("IndexError")).toBeInTheDocument();
    expect(within(table).getByText("Not fixed")).toBeInTheDocument();
    expect(within(table).getByRole("link", { name: "KeyError" })).toHaveAttribute("href", "/projects/1/incidents/1");
  });
});

describe("incident detail", () => {
  it("shows the crash, the fix, the replay and the PR link", async () => {
    const backend = fakeBackend({
      ...OWNER,
      incidents: [incident({ status: "pr_opened", pr_url: "https://github.com/Esteban-Gonzalez-Cer/bookstore-demo/pull/3" })],
      events: [DETECTED],
      jobs: [JOB],
    });
    renderApp(backend, "/projects/1/incidents/1");
    expect(await screen.findByText("return DISCOUNTS[code]")).toBeInTheDocument();
    expect(screen.getByText("POST /carts/1/discount")).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "'bookworm15'" })).toBeInTheDocument();
    const pr = await screen.findByRole("link", { name: "Esteban-Gonzalez-Cer/bookstore-demo/pull/3" });
    expect(pr).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByText("fixed")).toBeInTheDocument();
    expect(screen.getByText("500")).toBeInTheDocument();
    expect(screen.getByText("200")).toBeInTheDocument();
    expect(screen.getByText("+ return DISCOUNTS[code.upper()]")).toHaveClass("diff-add");
  });

  it("shows the model's text as text, never as HTML", async () => {
    const backend = fakeBackend({ ...OWNER, incidents: [incident()], events: [DETECTED], jobs: [JOB] });
    const { container } = renderApp(backend, "/projects/1/incidents/1");
    expect(await screen.findByText(/<img src=x onerror=alert\(1\)>/)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });

  it("does not link a PR address that is not GitHub over https", async () => {
    const backend = fakeBackend({ ...OWNER, incidents: [incident({ status: "pr_opened", pr_url: "javascript:alert(1)" })] });
    renderApp(backend, "/projects/1/incidents/1");
    await screen.findByRole("heading", { name: "KeyError" });
    expect(screen.queryByText(/Draft pull request:/)).not.toBeInTheDocument();
  });

  it("adds timeline steps live", async () => {
    const backend = fakeBackend({ ...OWNER, incidents: [incident({ status: "fixing" })], events: [DETECTED] });
    renderApp(backend, "/projects/1/incidents/1");
    await screen.findByText("detected info");
    backend.pushEvent(event(2, "ai_fix", "started"));
    expect(await screen.findByText("ai_fix started")).toBeInTheDocument();
  });

  it("offers a retry for an incident that was not fixed", async () => {
    const backend = fakeBackend({ ...OWNER, incidents: [incident({ status: "not_fixed" })] });
    renderApp(backend, "/projects/1/incidents/1");
    await userEvent.click(await screen.findByRole("button", { name: "Retry fix" }));
    await screen.findByText("retry_fix: ok");
    expect(backend.state.commands).toMatchObject([{ name: "retry_fix", args: { incident_id: 1 } }]);
  });

  it("says when an incident does not exist", async () => {
    renderApp(fakeBackend(OWNER), "/projects/1/incidents/99");
    expect(await screen.findByText("No such incident.")).toBeInTheDocument();
  });

  it("does not show another project's incident under this one", async () => {
    const backend = fakeBackend({ ...OWNER, projects: [project(), project({ id: 2 })], incidents: [incident({ project_id: 2 })] });
    renderApp(backend, "/projects/1/incidents/1");
    expect(await screen.findByText("No such incident.")).toBeInTheDocument();
  });
});
