import { NavLink, Outlet } from "react-router-dom";

import { useAuth } from "../auth";
import { SAMPLE } from "../mode";

export function Layout() {
  const { email, signOut } = useAuth();
  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          trace-driven-repro{SAMPLE && <span className="chip busy">Sample data</span>}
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
    </div>
  );
}
