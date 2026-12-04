import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { fakeBackend, incident } from "./fakeBackend";
import { renderApp } from "./render";

const where = () => screen.getByTestId("where").textContent;

describe("who sees what", () => {
  it("sends a signed-out visitor to sign in, and shows no data", async () => {
    const backend = fakeBackend({ incidents: [incident()] });
    renderApp(backend, "/incidents");
    await waitFor(() => expect(where()).toBe("/sign-in"));
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByText("KeyError")).not.toBeInTheDocument();
  });

  it("sends a signed-in account that is not on the allow-list to the pending page", async () => {
    const backend = fakeBackend({ session: { email: "stranger@example.com" }, incidents: [incident()] });
    renderApp(backend, "/incidents/1");
    await waitFor(() => expect(where()).toBe("/pending"));
    expect(screen.getByText("stranger@example.com")).toBeInTheDocument();
    expect(screen.queryByText("KeyError")).not.toBeInTheDocument();
  });

  it("shows the overview to an allow-listed account", async () => {
    const backend = fakeBackend({ session: { email: "owner@example.com" }, allowed: true, incidents: [incident()] });
    renderApp(backend, "/");
    expect(await screen.findByRole("heading", { name: "Overview" })).toBeInTheDocument();
    expect(await screen.findByText("KeyError")).toBeInTheDocument();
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
    expect(await screen.findByRole("heading", { name: "Overview" })).toBeInTheDocument();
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
    await screen.findByRole("heading", { name: "Overview" });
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
