/**
 * Load one API resource for a screen: cached copy first (if the screen allows caching), then
 * the network. Exposes `stale` (showing cached data because the last fetch failed) and
 * `fetchedAt`, so screens can say how old what they show is.
 */
import { useCallback, useEffect, useRef, useState } from 'react';

import { api, ApiError, buildQuery, describeError, type Query } from '@/lib/api';
import { cacheScope } from '@/lib/auth';
import { cacheRead, cacheRemove, cacheWrite } from '@/lib/cache';

export type Resource<T> = {
  data: T | null;
  error: string | null;
  /** HTTP status of the last failure (0 = network). */
  errorStatus: number | null;
  loading: boolean;
  refreshing: boolean;
  stale: boolean;
  fetchedAt: number | null;
  reload: () => Promise<void>;
  /** Replace the data locally (after a successful write returned the new record). */
  setData: (data: T) => void;
};

type Options = {
  query?: Query;
  /** Keep an offline copy (read-only data only; never for conversations or secrets). */
  cache?: boolean;
  /** Cache under this key instead of path + query (for queries with a moving time window). */
  cacheKey?: string;
  /** Skip loading (for example until a parameter is known). */
  enabled?: boolean;
};

type State<T> = {
  key: string | null;
  data: T | null;
  error: string | null;
  errorStatus: number | null;
  loading: boolean;
  refreshing: boolean;
  stale: boolean;
  fetchedAt: number | null;
};

function initial<T>(key: string | null, enabled: boolean): State<T> {
  return {
    key,
    data: null,
    error: null,
    errorStatus: null,
    loading: !!key && enabled,
    refreshing: false,
    stale: false,
    fetchedAt: null,
  };
}

export function useResource<T>(path: string | null, options: Options = {}): Resource<T> {
  const { query, cache = false, enabled = true } = options;
  const key = path ? path + buildQuery(query) : null;
  const storeKey = options.cacheKey ?? key;
  const [state, setState] = useState<State<T>>(() => initial<T>(key, enabled));
  // A new path or query starts from scratch (adjusting state during render, as React recommends).
  if (state.key !== key) setState(initial<T>(key, enabled));

  const generation = useRef(0);
  const hasData = useRef(false);
  const queryRef = useRef(query);
  useEffect(() => {
    queryRef.current = query;
  });

  const load = useCallback(
    async (mode: 'initial' | 'refresh') => {
      if (!key || !path || !enabled) return;
      const gen = ++generation.current;
      if (mode === 'refresh') setState((s) => ({ ...s, refreshing: true }));
      try {
        const result = await api<T>(path, { query: queryRef.current });
        if (gen !== generation.current) return;
        hasData.current = true;
        setState((s) => ({
          ...s,
          data: result,
          error: null,
          errorStatus: null,
          stale: false,
          fetchedAt: Date.now(),
          loading: false,
          refreshing: false,
        }));
        if (cache && storeKey) void cacheWrite(cacheScope(), storeKey, result);
      } catch (err) {
        if (gen !== generation.current) return;
        const status = err instanceof ApiError ? err.status : null;
        if (status === 403 || status === 404) {
          // Deleted, or access was removed: never keep showing (or storing) the old copy.
          hasData.current = false;
          if (cache && storeKey) void cacheRemove(cacheScope(), storeKey);
          setState((s) => ({ ...s, data: null, error: describeError(err), errorStatus: status, stale: false, loading: false, refreshing: false }));
          return;
        }
        // Network or server trouble: keep showing what we had; mark it stale.
        setState((s) => ({
          ...s,
          error: describeError(err),
          errorStatus: status,
          stale: hasData.current ? true : s.stale,
          loading: false,
          refreshing: false,
        }));
      }
    },
    [key, storeKey, path, cache, enabled],
  );

  useEffect(() => {
    hasData.current = false;
    if (!key || !enabled) return;
    let cancelled = false;
    (async () => {
      if (cache && storeKey) {
        const entry = await cacheRead<T>(cacheScope(), storeKey);
        if (entry && !cancelled && !hasData.current) {
          hasData.current = true;
          // Shown until the network confirms it.
          setState((s) => ({ ...s, data: entry.data, fetchedAt: entry.fetchedAt, stale: true }));
        }
      }
      if (!cancelled) await load('initial');
    })();
    const gens = generation;
    return () => {
      cancelled = true;
      gens.current++;
    };
  }, [key, storeKey, enabled, cache, load]);

  const reload = useCallback(() => load('refresh'), [load]);
  const setData = useCallback((next: T) => {
    hasData.current = true;
    setState((s) => ({ ...s, data: next, stale: false, fetchedAt: Date.now() }));
  }, []);

  return {
    data: state.data,
    error: state.error,
    errorStatus: state.errorStatus,
    loading: state.loading,
    refreshing: state.refreshing,
    stale: state.stale,
    fetchedAt: state.fetchedAt,
    reload,
    setData,
  };
}
