import { useState } from "react";

import { useBackend } from "../auth";
import type { CommandName } from "../types";

const WAIT_MS = 30_000;
const EVERY_MS = 1_500;

/**
 * A dashboard button. It only adds a row to `commands` (the database allows allow-listed users
 * the three known names); the backend on the owner's Mac picks it up and writes back a result.
 */
export function CommandButton({
  name,
  args,
  label,
  primary = false,
}: {
  name: CommandName;
  args?: Record<string, number>;
  label: string;
  primary?: boolean;
}) {
  const backend = useBackend();
  const [state, setState] = useState<"idle" | "waiting">("idle");
  const [result, setResult] = useState<string | null>(null);

  async function press() {
    setState("waiting");
    setResult(null);
    try {
      const id = await backend.sendCommand(name, args);
      const deadline = Date.now() + WAIT_MS;
      while (Date.now() < deadline) {
        const row = await backend.command(id);
        if (row?.handled_at) {
          setResult(row.result ?? "done");
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, EVERY_MS));
      }
      setResult("Sent. The backend has not answered yet: is it running?");
    } catch (e) {
      setResult(e instanceof Error ? `Not sent: ${e.message}` : "Not sent.");
    } finally {
      setState("idle");
    }
  }

  return (
    <span className="command">
      <button type="button" className={`button ${primary ? "primary" : ""}`} disabled={state === "waiting"} onClick={() => void press()}>
        {state === "waiting" ? "Waiting for the backend…" : label}
      </button>
      {result && (
        <span className="muted command-result" role="status">
          {result}
        </span>
      )}
    </span>
  );
}
