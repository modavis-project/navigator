import { useEffect, useState } from "react";
import { publicGetJson } from "./api";
import { PublicReadError } from "./requestCache";

export function useRecord<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [failure, setFailure] = useState<Error | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    setData(null); setFailure(null);
    if (!path) return;
    const controller = new AbortController();
    publicGetJson<T>(path, controller.signal)
      .then(value => { if (!controller.signal.aborted) setData(value); })
      .catch(error => { if (!controller.signal.aborted) setFailure(error); });
    return () => controller.abort();
  }, [path, attempt]);
  return { data, error: failure?.message ?? "", status: failure instanceof PublicReadError ? failure.status : undefined,
    retry: () => { setFailure(null); setAttempt(value => value + 1); } };
}
