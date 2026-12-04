import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { App } from "./App";
import { supabaseBackend, type Backend } from "./backend";
import { ConfigError, readConfig } from "./config";
import "./styles.css";

const root = createRoot(document.getElementById("root") as HTMLElement);

/** Supabase, or made-up data under `npm run dev:sample` (never in a production build). */
async function pickBackend(): Promise<Backend> {
  // Written out here (not the SAMPLE constant) so the build drops the sample module entirely.
  if (import.meta.env.DEV && import.meta.env.VITE_SAMPLE_DATA === "1") {
    const { sampleBackend } = await import("./test/sample");
    return sampleBackend();
  }
  return supabaseBackend(readConfig(import.meta.env));
}

pickBackend().then(
  (backend) =>
    root.render(
      <StrictMode>
        <BrowserRouter>
          <App backend={backend} />
        </BrowserRouter>
      </StrictMode>,
    ),
  (error: unknown) => {
    const text = error instanceof ConfigError ? error.message : "The dashboard could not start.";
    root.render(
      <div className="centered">
        <div className="card narrow">
          <h1>Setup needed</h1>
          <p>{text}</p>
          <p className="muted">See dashboard/.env.example.</p>
        </div>
      </div>,
    );
  },
);
