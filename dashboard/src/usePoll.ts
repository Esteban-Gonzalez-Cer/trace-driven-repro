import { useCallback, useEffect, useMemo, useRef, useState } from "react";

interface Result<T> {
  /** Which `deps` this answer belongs to (see `scope` below). */
  scope: object;
  data: T | null;
  error: string | null;
  loaded: boolean;
}

/**
 * Load data now, every `everyMs` (0: only on demand), and whenever `reload` is called.
 *
 * When `deps` change (another project, another incident), the old answer is dropped at once: the
 * page sees `data: null, loaded: false` until the new one arrives, never the previous item's data.
 * An answer that arrives after a newer request was sent is ignored, so a slow reply for the old
 * item cannot overwrite the new one.
 */
export function usePoll<T>(load: () => Promise<T>, everyMs: number, deps: unknown[] = []) {
  // A fresh object each time `deps` change; answers are tagged with it.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const scope = useMemo(() => ({}), deps);
  const [result, setResult] = useState<Result<T>>({ scope, data: null, error: null, loaded: false });
  const loadRef = useRef(load);
  loadRef.current = load;
  const scopeRef = useRef(scope);
  scopeRef.current = scope;
  const sequence = useRef(0);

  const reload = useCallback(async () => {
    const mine = ++sequence.current;
    const forScope = scopeRef.current;
    try {
      const data = await loadRef.current();
      if (mine === sequence.current) setResult({ scope: forScope, data, error: null, loaded: true });
    } catch (e) {
      if (mine !== sequence.current) return;
      const error = e instanceof Error ? e.message : "could not load";
      // A failed refresh keeps what was shown for the same item; another item's data is dropped.
      setResult((now) => ({ scope: forScope, data: now.scope === forScope ? now.data : null, error, loaded: true }));
    }
  }, []);

  useEffect(() => {
    void reload();
    const timer = everyMs ? window.setInterval(() => void reload(), everyMs) : undefined;
    return () => {
      window.clearInterval(timer);
      sequence.current += 1; // answers still on their way are for the old deps (or an unmounted page)
    };
  }, [reload, everyMs, scope]);

  const current = result.scope === scope;
  return {
    data: current ? result.data : null,
    error: current ? result.error : null,
    loaded: current && result.loaded,
    reload,
  };
}
