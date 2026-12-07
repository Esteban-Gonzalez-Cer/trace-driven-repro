import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";

import { AuthProvider, RequireAllowed, SignedOutOnly } from "./auth";
import type { Backend } from "./backend";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { Layout } from "./components/Layout";
import { ForgotPassword } from "./pages/ForgotPassword";
import { IncidentDetail } from "./pages/IncidentDetail";
import { NewProject } from "./pages/NewProject";
import { Pending } from "./pages/Pending";
import { ProjectIncidents } from "./pages/ProjectIncidents";
import { ProjectOverview } from "./pages/ProjectOverview";
import { Projects } from "./pages/Projects";
import { ProjectSettings } from "./pages/ProjectSettings";
import { ProjectShell } from "./pages/ProjectShell";
import { ResetPassword } from "./pages/ResetPassword";
import { SignIn } from "./pages/SignIn";
import { SignUp } from "./pages/SignUp";

/** One page, fenced off: if it throws while drawing, only its place shows a notice. */
function Guard({ children }: { children: ReactNode }) {
  return <ErrorBoundary resetKey={useLocation().pathname}>{children}</ErrorBoundary>;
}

export function App({ backend }: { backend: Backend }) {
  return (
    <AuthProvider backend={backend}>
      <Routes>
        <Route path="/sign-in" element={<Guard><SignedOutOnly><SignIn /></SignedOutOnly></Guard>} />
        <Route path="/sign-up" element={<Guard><SignedOutOnly><SignUp /></SignedOutOnly></Guard>} />
        <Route path="/forgot" element={<Guard><SignedOutOnly><ForgotPassword /></SignedOutOnly></Guard>} />
        <Route path="/reset" element={<Guard><ResetPassword /></Guard>} />
        <Route path="/pending" element={<Guard><Pending /></Guard>} />
        <Route element={<RequireAllowed><Layout /></RequireAllowed>}>
          <Route path="/" element={<Guard><Projects /></Guard>} />
          <Route path="/projects/new" element={<Guard><NewProject /></Guard>} />
          <Route path="/projects/:projectId" element={<Guard><ProjectShell /></Guard>}>
            <Route index element={<Guard><ProjectOverview /></Guard>} />
            <Route path="incidents" element={<Guard><ProjectIncidents /></Guard>} />
            <Route path="incidents/:incidentId" element={<Guard><IncidentDetail /></Guard>} />
            <Route path="settings" element={<Guard><ProjectSettings /></Guard>} />
          </Route>
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AuthProvider>
  );
}
