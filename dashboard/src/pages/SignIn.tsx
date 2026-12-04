import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";

import { useBackend } from "../auth";
import { AuthCard, Notice } from "../components/AuthCard";
import { SAMPLE } from "../mode";
import type { Provider } from "../types";

export function SignIn() {
  const backend = useBackend();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const problem = await backend.signIn(email.trim(), password);
    setBusy(false);
    // One message for every failure: the page never says whether an email has an account.
    if (problem) setError(SAMPLE ? problem : "Wrong email or password, or the email is not confirmed yet.");
  }

  async function oauth(provider: Provider) {
    setError(null);
    const problem = await backend.signInWith(provider);
    if (problem) setError(`Could not start ${provider === "github" ? "GitHub" : "Google"} sign-in: ${problem}`);
  }

  return (
    <AuthCard title="Sign in">
      <div className="stack">
        <button type="button" className="button wide" onClick={() => void oauth("github")}>
          Continue with GitHub
        </button>
        <button type="button" className="button wide" onClick={() => void oauth("google")}>
          Continue with Google
        </button>
      </div>
      <div className="divider">or with email</div>
      <form className="stack" onSubmit={(e) => void submit(e)}>
        <label>
          Email
          <input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        {error && <Notice kind="error">{error}</Notice>}
        <button type="submit" className="button primary wide" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
      <p className="links">
        <Link to="/forgot">Forgot your password?</Link>
        <Link to="/sign-up">Create an account</Link>
      </p>
    </AuthCard>
  );
}
