import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../services/api';

export interface PollState<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  updatedAt: Date | null;
  refresh: () => Promise<void>;
}

/** Fetches `path` immediately and then every `intervalMs` (0 = once). Keeps the last good data on error. */
export function usePoll<T>(path: string | null, intervalMs = 5000): PollState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(!!path);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const alive = useRef(true);

  const refresh = useCallback(async () => {
    if (!path) return;
    try {
      const d = await api.get<T>(path);
      if (!alive.current) return;
      setData(d);
      setError(null);
      setUpdatedAt(new Date());
    } catch (e) {
      if (alive.current) setError((e as Error).message);
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    alive.current = true;
    setLoading(!!path);
    refresh();
    if (!path || !intervalMs) return () => { alive.current = false; };
    const id = window.setInterval(refresh, intervalMs);
    return () => {
      alive.current = false;
      window.clearInterval(id);
    };
  }, [path, intervalMs, refresh]);

  return { data, error, loading, updatedAt, refresh };
}
