/** Run one write (acknowledge, change status, add a note) with busy and error state. */
import { useCallback, useRef, useState } from 'react';

import { describeError } from '@/lib/api';

export type Action = {
  busy: string | null;
  error: string | null;
  /** Runs `fn` unless another action is in flight; returns whether it succeeded. */
  run: (name: string, fn: () => Promise<void>) => Promise<boolean>;
  clearError: () => void;
};

export function useAction(): Action {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const run = useCallback(async (name: string, fn: () => Promise<void>) => {
    if (inFlight.current) return false;
    inFlight.current = true;
    setBusy(name);
    setError(null);
    try {
      await fn();
      return true;
    } catch (err) {
      setError(describeError(err));
      return false;
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }, []);
  const clearError = useCallback(() => setError(null), []);
  return { busy, error, run, clearError };
}
