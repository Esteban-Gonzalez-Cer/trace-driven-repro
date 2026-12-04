import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { fakeBackend, incident, project } from "./fakeBackend";
import { renderApp } from "./render";

const where = () => screen.getByTestId("where").textContent;

describe("who sees what", () => {
  it("sends a signed-out visitor to sign in, and shows no data", async () => {
    const backend = fakeBackend({ incidents: [incident()] });
    renderApp(backend, "/projects/1/incidents");
    await waitFor(() => expect(where()).toBe("/sign-in"));
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByText("KeyError")).not.toBeInTheDocument();
  });

  it("sends a signed-in account that is not on the allow-list to the pending page", async () => {
    const backend = fakeBackend({ session: { email: "stranger@example.com" }, incidents: [incident()] });
    renderApp(backend, "/projects/1/incidents/1");
    await waitFor(() => expect(where()).toBe("/pending"));
    expect(screen.getByText("stranger@example.com")).toBeInTheDocument();
    expect(screen.queryByText("KeyError")).not.toBeInTheDocument();
  });

  it("shows the projects to an allow-listed account", async () => {
    const backend = fakeBackend({ session: { email: "owner@example.com" }, allowed: true, projects: [project()] });
    renderApp(backend, "/");
    expect(await screen.findByRole("heading", { name: "Projects" })).toBeInTheDocument();
    expect(await screen.findByText("owner/bookstore-demo")).toBeInTheDocument();
    expect(where()).toBe("/");
  });

  it("keeps a signed-in account off the sign-in pages", async () => {
    const backend = fakeBackend({ session: { email: "owner@example.com" }, allowed: true });
    renderApp(backend, "/sign-in");
    await waitFor(() => expect(where()).toBe("/"));
  });

  it("signs in with email, then lets an allowed account in", async () => {
    const backend = fakeBackend({ allowed: true });
    renderApp(backend, "/");
    await screen.findByRole("heading", { name: "Sign in" });
    await userEvent.type(screen.getByLabelText("Email"), "owner@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "Right-password-1");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Projects" })).toBeInTheDocument();
  });

  it("gives one message for every failed sign-in", async () => {
    renderApp(fakeBackend(), "/sign-in");
    await userEvent.type(await screen.findByLabelText("Email"), "someone@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText(/Wrong email or password/)).toBeInTheDocument();
  });

  it("starts GitHub and Google sign-in", async () => {
    const backend = fakeBackend();
    renderApp(backend, "/sign-in");
    await userEvent.click(await screen.findByRole("button", { name: "Continue with GitHub" }));
    await userEvent.click(screen.getByRole("button", { name: "Continue with Google" }));
    expect(backend.calls).toEqual(["oauth:github", "oauth:google"]);
  });

  it("signs out back to the sign-in page", async () => {
    const backend = fakeBackend({ session: { email: "owner@example.com" }, allowed: true });
    renderApp(backend, "/");
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(where()).toBe("/sign-in"));
    expect(backend.calls).toContain("signOut");
  });

  it("takes a password-recovery link to the reset page", async () => {
    const backend = fakeBackend({ session: { email: "owner@example.com" }, allowed: true });
    renderApp(backend, "/");
    await screen.findByRole("heading", { name: "Projects" });
    backend.emitAuth("PASSWORD_RECOVERY", { email: "owner@example.com" });
    await waitFor(() => expect(where()).toBe("/reset"));
  });

  it("refuses a weak new password on sign-up", async () => {
    const backend = fakeBackend();
    renderApp(backend, "/sign-up");
    await userEvent.type(await screen.findByLabelText("Email"), "new@example.com");
    const [password] = screen.getAllByLabelText(/Password/);
    await userEvent.type(password!, "short");
    await userEvent.click(screen.getByRole("button", { name: /Create/ }));
    expect(backend.calls).toEqual([]);
  });
});

describe("honest failures", () => {
  it("sample data never pretends to sign in or send email", async () => {
    const { sampleBackend } = await import("./sample");
    const backend = sampleBackend();
    expect(await backend.signInWith("github")).toMatch(/not connected/);
    expect(await backend.signUp("a@example.com", "Long-enough-1")).toMatch(/not connected/);
    expect(await backend.sendReset("a@example.com")).toMatch(/not connected/);
  });

  it("shows why a GitHub sign-in could not start", async () => {
    const backend = fakeBackend();
    backend.signInWith = async () => "Unsupported provider: provider is not enabled";
    renderApp(backend, "/sign-in");
    await userEvent.click(await screen.findByRole("button", { name: "Continue with GitHub" }));
    expect(await screen.findByText(/provider is not enabled/)).toBeInTheDocument();
  });

  it("shows a reset error from the service instead of claiming a link was sent", async () => {
    const backend = fakeBackend();
    backend.sendReset = async () => "email rate limit exceeded";
    renderApp(backend, "/forgot");
    await userEvent.type(await screen.findByLabelText("Email"), "a@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByText("email rate limit exceeded")).toBeInTheDocument();
    expect(screen.queryByText(/on its way/)).not.toBeInTheDocument();
  });
});
