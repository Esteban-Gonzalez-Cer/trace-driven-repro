import { useState } from "react";
import { Navigate } from "react-router-dom";

import { Loading, useAuth } from "../auth";
import { AuthCard, Notice } from "../components/AuthCard";

export function Pending() {
  const { access, email, recheck, signOut } = useAuth();
  const [checked, setChecked] = useState(false);
  if (access === "loading") return <Loading />;
  if (access === "signed_out") return <Navigate to="/sign-in" replace />;
  if (access === "allowed") return <Navigate to="/" replace />;
  return (
    <AuthCard title="Access pending">
      <p>
        <strong>{email}</strong> does not have access yet.
      </p>
      {checked && <Notice kind="info">Still not on the list.</Notice>}
      <div className="row">
        <button
          type="button"
          className="button primary"
          onClick={() => void recheck().then(() => setChecked(true))}
        >
          Check again
        </button>
        <button type="button" className="button" onClick={() => void signOut()}>
          Sign out
        </button>
      </div>
    </AuthCard>
  );
}
