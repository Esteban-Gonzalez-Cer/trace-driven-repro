import { NavLink, Outlet } from "react-router-dom";

import { useAuth } from "../auth";

export function Layout() {
  const { email, signOut } = useAuth();
  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="dot ok" aria-hidden /> trace-driven-repro <span className="muted">live demo</span>
        </div>
        <nav>
          <NavLink to="/" end>
            Overview
          </NavLink>
          <NavLink to="/incidents">Incidents</NavLink>
        </nav>
        <div className="who">
          <span className="muted">{email}</span>
          <button type="button" className="button small" onClick={() => void signOut()}>
            Sign out
          </button>
        </div>
      </header>
      <main className="content">
        <Outlet />
      </main>
      <footer className="footer muted">
        Demo of an AI that drafts fixes for crashes. The bugs were planted on purpose; every pull
        request is a draft for a person to review.
      </footer>
    </div>
  );
}
