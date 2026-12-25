import { useEffect, useState } from "react";

type State<T> = { data?: T; error?: string };

/** Loads again when a dependency changes. An answer that comes too late is ignored. */
export function useLoad<T>(load: (signal: AbortSignal) => Promise<T>, dependencies: unknown[]) {
  const [state, setState] = useState<State<T>>({});
  useEffect(() => {
    const control = new AbortController();
    load(control.signal).then(
      (data) => !control.signal.aborted && setState({ data }),
      (error: Error) =>
        !control.signal.aborted && setState((old) => ({ ...old, error: error.message })),
    );
    return () => control.abort();
    // oxlint-disable-next-line react-hooks/exhaustive-deps -- the caller names what matters
  }, dependencies);
  return state;
}
