/**
 * Who is signed in, and whether they may see the data. "Allowed" comes from the database
 * (`is_allowed()`: a confirmed email on the allow-list); the page only uses it to choose what to
 * show. Even if someone forced the page past this gate, row-level security returns no rows.
 */
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";

import type { Backend } from "./backend";

export type Access = "loading" | "signed_out" | "pending" | "allowed";

interface AuthState {
  access: Access;
  email: string | null;
  recovering: boolean;
  recheck: () => Promise<void>;
  endRecovery: () => void;
  signOut: () => Promise<void>;
}

const BackendContext = createContext<Backend | null>(null);
const AuthContext = createContext<AuthState | null>(null);

export function useBackend(): Backend {
  const backend = useContext(BackendContext);
  if (!backend) throw new Error("no backend");
  return backend;
}

export function useAuth(): AuthState {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("no auth");
  return auth;
}

export function AuthProvider({ backend, children }: { backend: Backend; children: ReactNode }) {
  const [access, setAccess] = useState<Access>("loading");
  const [email, setEmail] = useState<string | null>(null);
  const [recovering, setRecovering] = useState(false);

  const decide = useCallback(
    async (signedIn: boolean) => {
      if (!signedIn) {
        setAccess("signed_out");
        return;
      }
      try {
        setAccess((await backend.isAllowed()) ? "allowed" : "pending");
      } catch {
        setAccess("pending");
      }
    },
    [backend],
  );

  useEffect(() => {
    let live = true;
    void backend.session().then((session) => {
      if (!live) return;
      setEmail(session?.email ?? null);
      void decide(session !== null);
    });
    const stop = backend.onAuthChange((event, session) => {
      if (event === "PASSWORD_RECOVERY") setRecovering(true);
      if (event === "SIGNED_IN" || event === "SIGNED_OUT") {
        setEmail(session?.email ?? null);
        void decide(session !== null);
      }
    });
    return () => {
      live = false;
      stop();
    };
  }, [backend, decide]);

  const recheck = useCallback(() => decide(email !== null), [decide, email]);
  const endRecovery = useCallback(() => setRecovering(false), []);
  const signOut = useCallback(async () => {
    await backend.signOut();
    setRecovering(false);
    setEmail(null);
    setAccess("signed_out");
  }, [backend]);

  return (
    <BackendContext.Provider value={backend}>
      <AuthContext.Provider value={{ access, email, recovering, recheck, endRecovery, signOut }}>{children}</AuthContext.Provider>
    </BackendContext.Provider>
  );
}

export function Loading() {
  return (
    <div className="centered muted" role="status">
      Loading…
    </div>
  );
}

/** The data pages: signed in AND on the allow-list. */
export function RequireAllowed({ children }: { children: ReactNode }) {
  const { access, recovering } = useAuth();
  const location = useLocation();
  if (recovering) return <Navigate to="/reset" replace />;
  if (access === "loading") return <Loading />;
  if (access === "signed_out") return <Navigate to="/sign-in" replace state={{ from: location.pathname }} />;
  if (access === "pending") return <Navigate to="/pending" replace />;
  return <>{children}</>;
}

/** Sign-in pages: someone already signed in goes on to where they belong. */
export function SignedOutOnly({ children }: { children: ReactNode }) {
  const { access, recovering } = useAuth();
  if (recovering) return <Navigate to="/reset" replace />;
  if (access === "loading") return <Loading />;
  if (access === "allowed") return <Navigate to="/" replace />;
  if (access === "pending") return <Navigate to="/pending" replace />;
  return <>{children}</>;
}
