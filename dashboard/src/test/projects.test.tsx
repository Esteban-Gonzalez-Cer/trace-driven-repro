import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { dsnFor, setupSnippet } from "../format";
import { changes, normalize, validate } from "../projectForm";
import { fakeBackend, incident, project, repo } from "./fakeBackend";
import { renderApp } from "./render";

const OWNER = { session: { email: "owner@example.com" }, allowed: true };
const where = () => screen.getByTestId("where").textContent;

describe("projects list", () => {
  it("lists projects with their status and open incidents", async () => {
    const backend = fakeBackend({
      ...OWNER,
      projects: [project(), project({ id: 2, name: "notes", status: "error", status_message: "must pin gunicorn" })],
      incidents: [incident(), incident({ id: 2, status: "pr_opened" })],
    });
    renderApp(backend, "/");
    const card = (await screen.findByRole("heading", { name: "bookstore" })).closest("a")!;
    expect(card).toHaveAttribute("href", "/projects/1");
    expect(within(card).getByText("Ready")).toBeInTheDocument();
    await waitFor(() => expect(card).toHaveTextContent("1 open incident"));
    const notes = screen.getByRole("heading", { name: "notes" }).closest("a")!;
    expect(within(notes).getByText("Needs attention")).toBeInTheDocument();
    expect(within(notes).getByText("must pin gunicorn")).toBeInTheDocument();
  });

  it("points to New project when there is none", async () => {
    renderApp(fakeBackend(OWNER), "/");
    expect(await screen.findByText("No project yet.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New project" })).toHaveAttribute("href", "/projects/new");
  });
});

describe("new project", () => {
  it("links to the GitHub App's install page", async () => {
    renderApp(fakeBackend(OWNER), "/projects/new");
    const link = await screen.findByRole("link", { name: "Connect GitHub" });
    expect(link).toHaveAttribute("href", "https://github.com/apps/trace-driven-repro/installations/new");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("syncs the repositories when GitHub sends the owner back, trusting nothing in the address", async () => {
    const backend = fakeBackend({ ...OWNER, syncedRepos: [repo()] });
    renderApp(backend, "/projects/new?installation_id=999&setup_action=install");
    expect(await screen.findByText("owner/bookstore-demo")).toBeInTheDocument();
    expect(backend.state.commands).toMatchObject([{ name: "sync_repos", args: {} }]);
    expect(where()).toBe("/projects/new");
  });

  it("imports a repository and creates the project", async () => {
    const backend = fakeBackend({ ...OWNER, repos: [repo(), repo({ repo_id: 78, full_name: "owner/blog" })] });
    renderApp(backend, "/projects/new");
    await userEvent.click(await screen.findByRole("button", { name: "Import owner/bookstore-demo" }));
    expect(screen.getByLabelText("Name")).toHaveValue("bookstore-demo");
    expect(screen.getByLabelText("Branch")).toHaveValue("main");
    await userEvent.type(screen.getByLabelText("App"), "bookstore.main:app");
    await userEvent.type(screen.getByLabelText("Server address"), "https://Bookstore.Example.com/");
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));
    await waitFor(() => expect(where()).toBe("/projects/1"));
    expect(backend.state.projects[0]).toMatchObject({
      repo_id: 77, app_module: "bookstore.main:app", public_url: "https://bookstore.example.com", status: "checking",
    });
    expect(await screen.findByText("Checking…")).toBeInTheDocument();
  });

  it("refuses bad fields before anything is sent", async () => {
    const backend = fakeBackend({ ...OWNER, repos: [repo()] });
    renderApp(backend, "/projects/new");
    await userEvent.click(await screen.findByRole("button", { name: "Import owner/bookstore-demo" }));
    await userEvent.type(screen.getByLabelText("App"), "bookstore.main:app --reload");
    await userEvent.type(screen.getByLabelText("Server address"), "http://10.0.0.5");
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));
    expect(await screen.findByText("module:attribute, such as app.main:app.")).toBeInTheDocument();
    expect(screen.getByText(/https:\/\/ and a public host name only/)).toBeInTheDocument();
    expect(backend.calls.filter((c) => c.startsWith("create"))).toEqual([]);
  });

  it("does not offer a repository that already has a project", async () => {
    renderApp(fakeBackend({ ...OWNER, repos: [repo()], projects: [project()] }), "/projects/new");
    expect(await screen.findByText("No repository to import.")).toBeInTheDocument();
  });

  it("shows the database's refusal", async () => {
    const backend = fakeBackend({ ...OWNER, repos: [repo()], failWrites: "at most 20 projects" });
    renderApp(backend, "/projects/new");
    await userEvent.click(await screen.findByRole("button", { name: "Import owner/bookstore-demo" }));
    await userEvent.type(screen.getByLabelText("App"), "app:app");
    await userEvent.type(screen.getByLabelText("Server address"), "https://shop.example.com");
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));
    expect(await screen.findByText("at most 20 projects")).toBeInTheDocument();
  });
});

describe("project settings", () => {
  const OWNED = { ...OWNER, projects: [project()] };

  it("shows the DSN and the setup lines, and copies the DSN", async () => {
    const write = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText: write }, configurable: true });
    renderApp(fakeBackend(OWNED), "/projects/1/settings");
    const dsn = `https://${"a".repeat(48)}@abcdefghijklmnop.supabase.co/functions/v1/ingest/1`;
    expect(await screen.findByLabelText("DSN")).toHaveValue(dsn);
    expect(screen.getByText(/RENDER_GIT_COMMIT/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Copy DSN" }));
    expect(write).toHaveBeenCalledWith(dsn);
    expect(await screen.findByText("Copied")).toBeInTheDocument();
  });

  it("saves only the fields that changed", async () => {
    const backend = fakeBackend(OWNED);
    renderApp(backend, "/projects/1/settings");
    const path = await screen.findByLabelText("Health path");
    await userEvent.clear(path);
    await userEvent.type(path, "/up");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(backend.calls).toContain("update:1:health_path"));
  });

  it("rotates the key only after a second click", async () => {
    const backend = fakeBackend(OWNED);
    renderApp(backend, "/projects/1/settings");
    await userEvent.click(await screen.findByRole("button", { name: "Rotate key" }));
    expect(backend.calls).not.toContain("rotate:1");
    expect(screen.getByText("The current DSN stops working at once.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Rotate key" }));
    await waitFor(() => expect(backend.calls).toContain("rotate:1"));
    expect(await screen.findByDisplayValue(new RegExp(`^https://${"c".repeat(48)}@`))).toBeInTheDocument();
  });

  it("deletes only after the name is typed", async () => {
    const backend = fakeBackend(OWNED);
    renderApp(backend, "/projects/1/settings");
    const button = await screen.findByRole("button", { name: "Delete project" });
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Project name to confirm"), "bookstor");
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Project name to confirm"), "e");
    await userEvent.click(button);
    await waitFor(() => expect(where()).toBe("/"));
    expect(backend.state.projects).toEqual([]);
  });

  it("says what a project that failed its check needs", async () => {
    const backend = fakeBackend({ ...OWNER, projects: [project({ status: "error", status_message: "requirements.lock must pin sentry-sdk" })] });
    renderApp(backend, "/projects/1");
    expect(await screen.findByText("requirements.lock must pin sentry-sdk")).toBeInTheDocument();
  });
});

describe("form rules", () => {
  const good = { name: "shop", branch: "main", python_version: "3.12", lock_file: "requirements.lock",
    server_kind: "asgi" as const, app_module: "shop.main:app", health_path: "/health",
    public_url: "https://shop.example.com" };  // prettier-ignore

  it("accepts a good project", () => {
    expect(validate(good)).toEqual({});
  });

  it.each([
    ["public_url", "https://127.0.0.1"],
    ["public_url", "https://shop.example.com:8443"],
    ["public_url", "https://user@shop.example.com"],
    ["public_url", "javascript:alert(1)"],
    ["app_module", "os.system('x'):y"],
    ["lock_file", "../secrets"],
    ["lock_file", "/etc/passwd"],
    ["health_path", "/../admin"],
    ["branch", "a..b"],
    ["branch", "main.lock"],
    ["python_version", "2.7"],
  ])("refuses %s = %s", (field, value) => {
    expect(validate({ ...good, [field]: value })).toHaveProperty(field);
  });

  it("normalizes the address and finds what changed", () => {
    expect(normalize({ ...good, public_url: " https://Shop.Example.com/ " }).public_url).toBe("https://shop.example.com");
    expect(changes(good, { ...good, branch: "trunk" })).toEqual({ branch: "trunk" });
  });

  it("builds the DSN from the Supabase address", () => {
    expect(dsnFor("https://abcdefgh.supabase.co", { id: 4, dsn_key: "k" })).toBe("https://k@abcdefgh.supabase.co/functions/v1/ingest/4");
    expect(dsnFor("http://127.0.0.1:54321", { id: 4, dsn_key: "k" })).toBe("http://k@127.0.0.1:54321/functions/v1/ingest/4");
    expect(setupSnippet("D")).toContain('dsn="D"');
  });
});
