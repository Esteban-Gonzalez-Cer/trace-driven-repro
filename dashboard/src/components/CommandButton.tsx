import type { CommandName } from "../types";
import { useCommand } from "../useCommand";

/** A button that sends one dashboard command and shows the backend's answer. */
export function CommandButton({
  name,
  args,
  label,
  primary = false,
  onDone,
}: {
  name: CommandName;
  args?: Record<string, number>;
  label: string;
  primary?: boolean;
  onDone?: (result: string) => void;
}) {
  const { run, waiting, result } = useCommand();
  return (
    <span className="command">
      <button
        type="button"
        className={`button ${primary ? "primary" : ""}`}
        disabled={waiting}
        onClick={() => void run(name, args).then((r) => onDone?.(r))}
      >
        {waiting ? "Waiting for the backend…" : label}
      </button>
      {result && (
        <span className="muted command-result" role="status">
          {result}
        </span>
      )}
    </span>
  );
}
