import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";

import { Loading, useAuth, useBackend } from "../auth";
import { AuthCard, Notice } from "../components/AuthCard";
import { passwordProblem } from "../password";

/** Reached from the reset email's link, which signs the browser in for this one purpose. */
export function ResetPassword() {
  const backend = useBackend();
  const { access, recheck, endRecovery } = useAuth();
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);

  if (access === "loading") return <Loading />;
  if (access === "signed_out") {
    return (
      <AuthCard title="Reset link expired">
        <Notice kind="error">This link is no longer valid. Ask for a new one.</Notice>
        <p className="links">
          <Link to="/forgot">Send a new link</Link>
        </p>
      </AuthCard>
    );
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const problem = passwordProblem(password);
    if (problem) {
      setError(problem);
      return;
    }
    const failed = await backend.updatePassword(password);
    if (failed) {
      setError(failed);
      return;
    }
    endRecovery();
    await recheck();
    navigate("/", { replace: true });
  }

  return (
    <AuthCard title="Choose a new password">
      <form className="stack" onSubmit={(e) => void submit(e)}>
        <label>
          New password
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
        <button type="submit" className="button primary wide">
          Save password
        </button>
      </form>
    </AuthCard>
  );
}
