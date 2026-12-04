import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";

import { useBackend } from "../auth";
import { AuthCard, Notice } from "../components/AuthCard";

export function ForgotPassword() {
  const backend = useBackend();
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    await backend.sendReset(email.trim());
    setSent(true); // the same answer whether or not the email has an account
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
