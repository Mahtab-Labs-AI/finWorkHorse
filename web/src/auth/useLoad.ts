import { useEffect, useState } from "react";

/** Runs `load` once, and again on retry. The result is undefined while it runs; it must not reject. */
export function useLoad<T>(load: () => Promise<T>) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<T>();

  useEffect(() => {
    let current = true;
    void load().then((loaded) => {
      if (current) setResult(() => loaded);
    });
    return () => {
      current = false;
    };
  }, [load, attempt]);

  const retry = () => {
    // The pressed button goes away, so keep keyboard and screen-reader users on the page.
    document.getElementById("page")?.focus();
    setResult(undefined);
    setAttempt((last) => last + 1);
  };

  return [result, retry] as const;
}
