/**
 * Wires push notifications into the app: registers the device once the session is verified,
 * unregisters it on sign-out, and opens the right screen when a notification is tapped —
 * waiting for sign-in first if needed (the session is never bypassed by a deep link).
 */
import * as Notifications from 'expo-notifications';
import { router } from 'expo-router';
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { Platform } from 'react-native';

import { onSignOut, useAuth } from '@/lib/auth';
import {
  installForegroundHandler,
  markNotificationRead,
  type PushStatus,
  registerForPush,
  routeForNotification,
  unregisterPush,
} from '@/lib/push';

let status: PushStatus | null = null;
const listeners = new Set<() => void>();
function setStatus(next: PushStatus | null) {
  status = next;
  for (const l of listeners) l();
}

/** Current push registration status, for the settings screen. */
export function usePushStatus(): [PushStatus | null, (ask: boolean) => Promise<void>] {
  const value = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => status,
  );
  return [value, async (ask: boolean) => setStatus(await registerForPush(ask))];
}

let pendingRoute: { route: string; data: Record<string, unknown> } | null = null;

export function PushBridge() {
  const { state } = useAuth();
  const signedIn = state.status === 'signed_in';
  const verified = signedIn && state.verified;
  const userId = signedIn ? state.me.user.id : null;
  const handled = useRef(new Set<string>());

  useEffect(() => {
    installForegroundHandler();
    return onSignOut(async () => {
      setStatus(null);
      await unregisterPush();
    });
  }, []);

  // Register once per verified sign-in (asks for permission the first time).
  useEffect(() => {
    if (!verified || !userId) return;
    let cancelled = false;
    registerForPush(true).then((s) => {
      if (!cancelled) setStatus(s);
    });
    return () => {
      cancelled = true;
    };
  }, [verified, userId]);

  const signedInRef = useRef(signedIn);
  useEffect(() => {
    signedInRef.current = signedIn;
  }, [signedIn]);
  const flush = () => {
    if (!pendingRoute || !signedInRef.current) return;
    const { route, data } = pendingRoute;
    pendingRoute = null;
    void markNotificationRead(data);
    router.push(route as never);
  };

  // Taps: while the app runs, and the one that launched it.
  useEffect(() => {
    if (Platform.OS === 'web') return;
    const open = (response: Notifications.NotificationResponse) => {
      const id = response.notification.request.identifier;
      if (handled.current.has(id)) return;
      handled.current.add(id);
      const data = (response.notification.request.content.data ?? {}) as Record<string, unknown>;
      pendingRoute = { route: routeForNotification(data), data };
      flush();
    };
    const sub = Notifications.addNotificationResponseReceivedListener(open);
    Notifications.getLastNotificationResponseAsync()
      .then((r) => r && open(r))
      .catch(() => {});
    return () => sub.remove();
  }, []);

  // A tap that arrived while signed out is opened right after sign-in.
  useEffect(() => {
    if (signedIn) flush();
  }, [signedIn]);

  return null;
}
