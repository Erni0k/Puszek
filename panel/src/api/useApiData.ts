import { useCallback, useEffect, useState } from "react";
import { ApiError, type ApiClient } from "./client";
import { useApi } from "./context";

export type ApiData<T> =
  | { state: "loading" }
  | { state: "error"; error: ApiError }
  | { state: "ready"; data: T };

/** Loads data once on mount; `reload` loads it again. `load` must be stable (module scope). */
export function useApiData<T>(load: (client: ApiClient) => Promise<T>) {
  const client = useApi();
  const [result, setResult] = useState<ApiData<T>>({ state: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let current = true;
    load(client).then(
      (data) => {
        if (current) setResult({ state: "ready", data });
      },
      (error: unknown) => {
        if (!current) return;
        // Anything but an ApiError is a bug: throw it during render so it reaches the
        // router's error page instead of leaving the page on "Loading…".
        setResult(() => {
          if (error instanceof ApiError) return { state: "error", error };
          throw error;
        });
      },
    );
    return () => {
      current = false;
    };
  }, [client, load, attempt]);

  const reload = useCallback(() => {
    setResult({ state: "loading" });
    setAttempt((value) => value + 1);
  }, []);

  return { result, reload };
}
