import { Navigate, Route, Routes } from "react-router-dom";

import { AuthProvider, RequireAllowed, SignedOutOnly } from "./auth";
import type { Backend } from "./backend";
import { Layout } from "./components/Layout";
import { ForgotPassword } from "./pages/ForgotPassword";
import { IncidentDetail } from "./pages/IncidentDetail";
import { Incidents } from "./pages/Incidents";
import { Overview } from "./pages/Overview";
import { Pending } from "./pages/Pending";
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
          <Route path="/" element={<Overview />} />
          <Route path="/incidents" element={<Incidents />} />
          <Route path="/incidents/:id" element={<IncidentDetail />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AuthProvider>
  );
}
