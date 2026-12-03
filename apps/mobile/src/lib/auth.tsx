/**
 * Sign-in state for the whole app.
 *
 * The API issues an opaque session token (POST /auth/login with issue_token=true). It is kept
 * in the platform keystore (lib/secure-storage.ts) and sent as a Bearer header. Sessions expire
 * server-side (SESSION_TTL_HOURS, 12 h by default) and cannot be refreshed, so the app signs the
 * user out when the expiry passes or any request comes back 401, and says why.
 *
 * Offline start: if the token is stored but the server cannot be reached, the app opens with
 * the last known profile and cached data, clearly marked offline; nothing is written until the
 * server confirms the session.
 */
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';

import { api, ApiError, configureApi } from '@/lib/api';
import { cacheClear, cacheRead, cacheWrite } from '@/lib/cache';
import { secureDelete, secureGet, secureSet } from '@/lib/secure-storage';
import type { LoginResult, Me } from '@/lib/types';

const TOKEN_KEY = 'itw.session.token';
const EXPIRES_KEY = 'itw.session.expires';
const ME_CACHE = '/auth/me';

export type AuthState =
  | { status: 'loading' }
  | { status: 'signed_out'; reason: string | null }
  | { status: 'signed_in'; me: Me; token: string; expiresAt: number; verified: boolean };

type AuthContextValue = {
  state: AuthState;
  me: Me | null;
  signIn: (email: string, password: string) => Promise<void>;
  signOut: (reason?: string | null) => Promise<void>;
  refreshMe: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

/** Hooks registered by other modules (push registration) that must run on sign-out. */
type SignOutHook = () => Promise<void>;
const signOutHooks = new Set<SignOutHook>();
export function onSignOut(hook: SignOutHook): () => void {
  signOutHooks.add(hook);
  return () => signOutHooks.delete(hook);
}

let currentScope = 'anonymous';
/** Cache scope: the signed-in user's id, so cached data never crosses accounts. */
export function cacheScope(): string {
  return currentScope;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({ status: 'loading' });
  const tokenRef = useRef<string | null>(null);

  const clearLocal = useCallback(async (reason: string | null) => {
    tokenRef.current = null;
    currentScope = 'anonymous';
    await Promise.all([secureDelete(TOKEN_KEY), secureDelete(EXPIRES_KEY), cacheClear()]);
    setState({ status: 'signed_out', reason });
  }, []);

  const expire = useCallback(() => {
    if (tokenRef.current) void clearLocal('Your session has ended. Sign in again.');
  }, [clearLocal]);

  useEffect(() => {
    configureApi({ getToken: () => tokenRef.current, onUnauthorized: expire });
  }, [expire]);

  // Restore a stored session on launch.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const [token, expires] = await Promise.all([secureGet(TOKEN_KEY), secureGet(EXPIRES_KEY)]);
      const expiresAt = expires ? Number(expires) : 0;
      if (!token || !expiresAt || expiresAt <= Date.now()) {
        if (token) await clearLocal('Your session has ended. Sign in again.');
        else if (!cancelled) setState({ status: 'signed_out', reason: null });
        return;
      }
      tokenRef.current = token;
      try {
        const me = await api<Me>('/auth/me');
        currentScope = me.user.id;
        await cacheWrite(me.user.id, ME_CACHE, me);
        if (!cancelled) setState({ status: 'signed_in', me, token, expiresAt, verified: true });
      } catch (err) {
        if (err instanceof ApiError && err.network) {
          // Offline: open with the last profile we saw for this token, if any.
          const scope = await secureGet('itw.session.user');
          const cached = scope ? await cacheRead<Me>(scope, ME_CACHE) : null;
          if (cached) {
            currentScope = cached.data.user.id;
            if (!cancelled) setState({ status: 'signed_in', me: cached.data, token, expiresAt, verified: false });
            return;
          }
          if (!cancelled) setState({ status: 'signed_out', reason: 'Cannot reach the server. Check your connection.' });
          tokenRef.current = null;
          return;
        }
        // A 401 is handled by onUnauthorized; anything else: start clean.
        if (!(err instanceof ApiError && err.status === 401)) await clearLocal(null);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [clearLocal]);

  // Sign out when the server-side expiry passes, even if the app stays open.
  useEffect(() => {
    if (state.status !== 'signed_in') return;
    const ms = state.expiresAt - Date.now();
    const timer = setTimeout(expire, Math.max(0, Math.min(ms, 2_147_000_000)));
    return () => clearTimeout(timer);
  }, [state, expire]);

  const signIn = useCallback(async (email: string, password: string) => {
    const result = await api<LoginResult>('/auth/login', {
      method: 'POST',
      body: { email, password, issue_token: true },
    });
    if (!result.token) throw new ApiError(500, 'The server did not issue a session token');
    const expiresAt = Date.parse(result.expires_at);
    tokenRef.current = result.token;
    currentScope = result.user.id;
    const { token: _token, expires_at: _expires, ...me } = result;
    await Promise.all([
      secureSet(TOKEN_KEY, result.token),
      secureSet(EXPIRES_KEY, String(expiresAt)),
      secureSet('itw.session.user', result.user.id),
      cacheWrite(result.user.id, ME_CACHE, me),
    ]);
    setState({ status: 'signed_in', me, token: result.token, expiresAt, verified: true });
  }, []);

  const signOut = useCallback(
    async (reason: string | null = null) => {
      for (const hook of signOutHooks) {
        try {
          await hook();
        } catch {
          // Best effort: a failed device unregistration must not block signing out.
        }
      }
      if (tokenRef.current) {
        try {
          await api('/auth/logout', { method: 'POST', timeoutMs: 5000 });
        } catch {
          // Offline: the token is still deleted locally and expires server-side.
        }
      }
      await secureDelete('itw.session.user');
      await clearLocal(reason);
    },
    [clearLocal],
  );

  const refreshMe = useCallback(async () => {
    if (state.status !== 'signed_in') return;
    const me = await api<Me>('/auth/me');
    await cacheWrite(me.user.id, ME_CACHE, me);
    setState({ ...state, me, verified: true });
  }, [state]);

  const value = useMemo<AuthContextValue>(
    () => ({ state, me: state.status === 'signed_in' ? state.me : null, signIn, signOut, refreshMe }),
    [state, signIn, signOut, refreshMe],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>');
  return ctx;
}

/** The signed-in profile; only call from screens behind the sign-in gate. */
export function useMe(): Me {
  const { me } = useAuth();
  if (!me) throw new Error('useMe called while signed out');
  return me;
}
