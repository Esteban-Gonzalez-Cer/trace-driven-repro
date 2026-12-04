import { useCallback, useState } from "react";

import { useBackend } from "./auth";
import type { CommandName } from "./types";

const WAIT_MS = 30_000;
const EVERY_MS = 1_500;

/**
 * Send a dashboard command and wait for the backend's answer. It only adds a row to `commands`
 * (the database allows allow-listed users the known names); the backend on the owner's Mac picks
 * it up and writes back a result.
 */
export function useCommand() {
  const backend = useBackend();
  const [waiting, setWaiting] = useState(false);
  const [result, setResult] = useState<string | null>(null);

  const run = useCallback(
    async (name: CommandName, args?: Record<string, number>): Promise<string> => {
      setWaiting(true);
      setResult(null);
      let answer: string;
      try {
        const id = await backend.sendCommand(name, args);
        answer = "Sent. The backend has not answered yet: is it running?";
        const deadline = Date.now() + WAIT_MS;
        while (Date.now() < deadline) {
          const row = await backend.command(id);
          if (row?.handled_at) {
            answer = row.result ?? "done";
            break;
          }
          await new Promise((resolve) => setTimeout(resolve, EVERY_MS));
        }
      } catch (e) {
        answer = e instanceof Error ? `Not sent: ${e.message}` : "Not sent.";
      }
      setResult(answer);
      setWaiting(false);
      return answer;
    },
    [backend],
  );

  return { run, waiting, result };
}
