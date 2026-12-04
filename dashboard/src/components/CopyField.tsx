import { useState } from "react";

/** A read-only value with a Copy button (multi-line values show as code). */
export function CopyField({ label, value, multiline = false }: { label: string; value: string; multiline?: boolean }) {
  const [copied, setCopied] = useState<"yes" | "no" | null>(null);
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied("yes");
    } catch {
      setCopied("no");
    }
  }
  return (
    <div className="copy-field">
      <div className="row spread">
        <span className="label">{label}</span>
        <span className="row">
          {copied && <span className="muted small" role="status">{copied === "yes" ? "Copied" : "Copy failed: select it by hand"}</span>}
          <button type="button" className="button small" onClick={() => void copy()} aria-label={`Copy ${label}`}>
            Copy
          </button>
        </span>
      </div>
      {multiline ? (
        <pre className="code">{value}</pre>
      ) : (
        <input readOnly value={value} aria-label={label} className="mono" onFocus={(e) => e.currentTarget.select()} />
      )}
    </div>
  );
}
