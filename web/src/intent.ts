import { useRef } from "react";

/**
 * One key for one intention. Pressing the button again after a timeout sends the same key, so the
 * server can answer with what it did the first time. A changed form is a new intention.
 */
export function useIntent() {
  const last = useRef<{ content: string; key: string }>(undefined);
  return {
    key(content: unknown): string {
      const text = JSON.stringify(content);
      if (last.current?.content !== text) {
        last.current = { content: text, key: crypto.randomUUID() };
      }
      return last.current.key;
    },
    done() {
      last.current = undefined;
    },
  };
}
