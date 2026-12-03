/**
 * Real-time updates from the API's existing WebSocket (GET /api/v1/ws/live).
 *
 * - Authenticates with the same Bearer token in the handshake header (React Native supports
 *   headers on WebSocket; the browser does not, so the web preview of this app has no live feed).
 * - The server filters events to the user's sites and re-checks the session every ~15 s.
 * - Reconnects with exponential backoff and jitter (1 s → 30 s), immediately when the app
 *   returns to the foreground or the network comes back, and not at all while backgrounded.
 * - A 1008 close means the session ended: the app re-checks /auth/me, which signs out on 401.
 * - The server heartbeats every 15 s; 45 s of silence is treated as a dead connection.
 */
import NetInfo from '@react-native-community/netinfo';
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AppState, Platform } from 'react-native';

import { api, API_BASE_URL, API_PREFIX } from '@/lib/api';
import { isOnline } from '@/lib/network';

export type LiveStatus = 'connecting' | 'live' | 'reconnecting' | 'offline' | 'unsupported';

export type LiveMessage = { type: string; [key: string]: unknown };
type Listener = (message: LiveMessage) => void;

type LiveContextValue = {
  status: LiveStatus;
  lastMessageAt: number | null;
  subscribe: (type: string, listener: Listener) => () => void;
};

const LiveContext = createContext<LiveContextValue | null>(null);

export function liveUrl(base: string = API_BASE_URL): string {
  return base.replace(/^http/, 'ws') + `${API_PREFIX}/ws/live`;
}

/** Backoff for attempt n (0-based): 1, 2, 4, … 30 s, ±20 % jitter. */
export function backoffMs(attempt: number, random: () => number = Math.random): number {
  const base = Math.min(30_000, 1000 * 2 ** attempt);
  return Math.round(base * (0.8 + 0.4 * random()));
}

const SILENCE_MS = 45_000;

type SocketFactory = (url: string, token: string) => WebSocket;

const defaultFactory: SocketFactory = (url, token) => {
  // React Native's WebSocket accepts a third argument with handshake headers.
  const RNWebSocket = WebSocket as unknown as new (
    url: string,
    protocols: string[] | undefined,
    options: { headers: Record<string, string> },
  ) => WebSocket;
  return new RNWebSocket(url, undefined, { headers: { Authorization: `Bearer ${token}` } });
};

export function LiveProvider({
  token,
  children,
  factory = defaultFactory,
}: {
  token: string | null;
  children: ReactNode;
  factory?: SocketFactory;
}) {
  const unsupported = Platform.OS === 'web';
  const [status, setStatus] = useState<LiveStatus>(unsupported ? 'unsupported' : 'connecting');
  const [lastMessageAt, setLastMessageAt] = useState<number | null>(null);
  const listeners = useRef(new Map<string, Set<Listener>>());

  useEffect(() => {
    if (!token || unsupported) return;
    let socket: WebSocket | null = null;
    let attempt = 0;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let silenceTimer: ReturnType<typeof setTimeout> | null = null;
    let stopped = false;
    // 'unknown' (seen at cold start) counts as foreground; only background/inactive pause the feed.
    let foreground = AppState.currentState !== 'background' && AppState.currentState !== 'inactive';
    let online = true;

    const clearTimers = () => {
      if (retryTimer) clearTimeout(retryTimer);
      if (silenceTimer) clearTimeout(silenceTimer);
      retryTimer = silenceTimer = null;
    };

    const armSilence = () => {
      if (silenceTimer) clearTimeout(silenceTimer);
      silenceTimer = setTimeout(() => socket?.close(), SILENCE_MS);
    };

    const scheduleRetry = () => {
      if (stopped || !foreground) return;
      if (!online) {
        setStatus('offline');
        return;
      }
      setStatus('reconnecting');
      const delay = backoffMs(attempt++);
      retryTimer = setTimeout(connect, delay);
    };

    const connect = () => {
      clearTimers();
      if (stopped || !foreground || !online) return;
      setStatus(attempt === 0 ? 'connecting' : 'reconnecting');
      const ws = factory(liveUrl(), token);
      socket = ws;
      ws.onopen = () => {
        attempt = 0;
        setStatus('live');
        armSilence();
      };
      ws.onmessage = (event) => {
        armSilence();
        setLastMessageAt(Date.now());
        let message: LiveMessage;
        try {
          message = JSON.parse(String(event.data)) as LiveMessage;
        } catch {
          return;
        }
        if (!message || typeof message.type !== 'string') return;
        for (const l of listeners.current.get(message.type) ?? []) l(message);
        for (const l of listeners.current.get('*') ?? []) l(message);
      };
      ws.onclose = (event) => {
        if (socket !== ws) return;
        socket = null;
        if (silenceTimer) clearTimeout(silenceTimer);
        if (event.code === 1008) {
          // Session ended or was refused: let /auth/me decide (a 401 signs the user out).
          void api('/auth/me').catch(() => {});
        }
        scheduleRetry();
      };
      ws.onerror = () => {
        // onclose follows and schedules the retry.
      };
    };

    const restart = () => {
      attempt = 0;
      socket?.close();
      socket = null;
      connect();
    };

    const appSub = AppState.addEventListener('change', (next) => {
      const nowForeground = next === 'active';
      if (nowForeground === foreground) return;
      foreground = nowForeground;
      if (foreground) restart();
      else {
        clearTimers();
        const s = socket;
        socket = null;
        s?.close();
      }
    });
    const netSub = NetInfo.addEventListener((state) => {
      const nowOnline = isOnline(state);
      if (nowOnline === online) return;
      online = nowOnline;
      if (online) restart();
      else setStatus('offline');
    });

    connect();
    return () => {
      stopped = true;
      clearTimers();
      appSub.remove();
      netSub();
      const s = socket;
      socket = null;
      s?.close();
    };
  }, [token, factory, unsupported]);

  const subscribe = useCallback((type: string, listener: Listener) => {
    const set = listeners.current.get(type) ?? new Set<Listener>();
    set.add(listener);
    listeners.current.set(type, set);
    return () => {
      set.delete(listener);
    };
  }, []);

  const value = useMemo<LiveContextValue>(
    () => ({ status, lastMessageAt, subscribe }),
    [status, lastMessageAt, subscribe],
  );
  return <LiveContext.Provider value={value}>{children}</LiveContext.Provider>;
}

export function useLive(): LiveContextValue {
  const ctx = useContext(LiveContext);
  if (!ctx) throw new Error('useLive must be used inside <LiveProvider>');
  return ctx;
}

/** Run `listener` for each live message of `type` while the component is mounted. */
export function useLiveEvent(type: string, listener: Listener): void {
  const { subscribe } = useLive();
  const ref = useRef(listener);
  useEffect(() => {
    ref.current = listener;
  });
  useEffect(() => subscribe(type, (m) => ref.current(m)), [subscribe, type]);
}
