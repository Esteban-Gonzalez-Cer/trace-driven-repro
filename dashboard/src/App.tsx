import { Navigate, Route, Routes } from "react-router-dom";

import { AuthProvider, RequireAllowed, SignedOutOnly } from "./auth";
import type { Backend } from "./backend";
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

export function App({ backend }: { backend: Backend }) {
  return (
    <AuthProvider backend={backend}>
      <Routes>
        <Route path="/sign-in" element={<SignedOutOnly><SignIn /></SignedOutOnly>} />
        <Route path="/sign-up" element={<SignedOutOnly><SignUp /></SignedOutOnly>} />
        <Route path="/forgot" element={<SignedOutOnly><ForgotPassword /></SignedOutOnly>} />
        <Route path="/reset" element={<ResetPassword />} />
        <Route path="/pending" element={<Pending />} />
        <Route element={<RequireAllowed><Layout /></RequireAllowed>}>
          <Route path="/" element={<Projects />} />
          <Route path="/projects/new" element={<NewProject />} />
          <Route path="/projects/:projectId" element={<ProjectShell />}>
            <Route index element={<ProjectOverview />} />
            <Route path="incidents" element={<ProjectIncidents />} />
            <Route path="incidents/:incidentId" element={<IncidentDetail />} />
            <Route path="settings" element={<ProjectSettings />} />
          </Route>
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AuthProvider>
  );
}
