import type { ReactNode } from "react";

import { SAMPLE } from "../mode";

export function AuthCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="centered">
      <div className="card narrow stack-lg">
        <div className="brand">
          trace-driven-repro{SAMPLE && <span className="chip busy">Sample data</span>}
        </div>
        <h1>{title}</h1>
        {children}
      </div>
    </main>
  );
}

export function Notice({ kind, children }: { kind: "error" | "info"; children: ReactNode }) {
  return (
    <p className={`notice ${kind}`} role={kind === "error" ? "alert" : "status"}>
      {children}
    </p>
  );
}
