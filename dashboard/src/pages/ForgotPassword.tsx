import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";

import { useBackend } from "../auth";
import { AuthCard, Notice } from "../components/AuthCard";

export function ForgotPassword() {
  const backend = useBackend();
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    // Supabase answers the same whether or not the email has an account; an error here is
    // about the service (for example its email limit), so it is shown.
    const problem = await backend.sendReset(email.trim());
    setError(problem);
    setSent(!problem);
  }

  return (
    <AuthCard title="Reset your password">
      {sent ? (
        <Notice kind="info">If that email has an account, a reset link is on its way.</Notice>
      ) : (
        <form className="stack" onSubmit={(e) => void submit(e)}>
          <label>
            Email
            <input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          {error && <Notice kind="error">{error}</Notice>}
          <button type="submit" className="button primary wide">
            Send reset link
          </button>
        </form>
      )}
      <p className="links">
        <Link to="/sign-in">Back to sign in</Link>
      </p>
    </AuthCard>
  );
}
