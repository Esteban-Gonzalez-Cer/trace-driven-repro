import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";

import { useBackend } from "../auth";
import { AuthCard, Notice } from "../components/AuthCard";
import { passwordProblem } from "../password";

export function SignUp() {
  const backend = useBackend();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const problem = passwordProblem(password);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    const failed = await backend.signUp(email.trim(), password);
    setBusy(false);
    if (failed) setError(failed);
    else setSent(true);
  }

  if (sent) {
    return (
      <AuthCard title="Check your email">
        <Notice kind="info">
          If the address can sign up, a confirmation link is on its way. Open it to finish, then sign in.
        </Notice>
        <p className="links">
          <Link to="/sign-in">Back to sign in</Link>
        </p>
      </AuthCard>
    );
  }
  return (
    <AuthCard title="Create an account">
      <p className="muted">
        Anyone can create an account, but only emails the owner has added can see the dashboard.
      </p>
      <form className="stack" onSubmit={(e) => void submit(e)}>
        <label>
          Email
          <input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete="new-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        <p className="hint">At least 10 characters, with lowercase, uppercase and a digit.</p>
        {error && <Notice kind="error">{error}</Notice>}
        <button type="submit" className="button primary wide" disabled={busy}>
          {busy ? "Creating…" : "Create account"}
        </button>
      </form>
      <p className="links">
        <Link to="/sign-in">I already have an account</Link>
      </p>
    </AuthCard>
  );
}
