/**
 * Push notifications (milestone 13).
 *
 * Flow: ask permission → get an Expo push token for this installation (needs the EAS project
 * id, see docs/MOBILE.md) → POST /notifications/devices → the API's `push` channel sends
 * through the Expo push service, which relays to APNs/FCM.
 *
 * Privacy: the server sends generic text only ("Critical alert — open the app…"); Android
 * channels are also marked PRIVATE so the lock screen hides content. The data payload holds
 * ids only, used to open the right screen when tapped (after sign-in if needed).
 *
 * Not available on simulators/emulators without Google Play services or in the web preview:
 * the status says so instead of pretending.
 */
import Constants from 'expo-constants';
import * as Device from 'expo-device';
import * as Notifications from 'expo-notifications';
import { AndroidImportance, AndroidNotificationVisibility } from 'expo-notifications';
import { Platform } from 'react-native';

import { api } from '@/lib/api';
import { secureDelete, secureGet, secureSet } from '@/lib/secure-storage';

const PUSH_TOKEN_KEY = 'itw.push.token';

export type PushStatus =
  | { state: 'unsupported'; reason: string }
  | { state: 'not_configured'; reason: string }
  | { state: 'denied'; reason: string }
  | { state: 'registered'; serverEnabled: boolean; tokenHint: string }
  | { state: 'error'; reason: string };

type Registration = { device: { token_hint: string }; push_enabled: boolean };

export function easProjectId(): string | null {
  const fromConfig = (Constants.expoConfig?.extra as { eas?: { projectId?: string } } | undefined)?.eas
    ?.projectId;
  const fromEnv = process.env.EXPO_PUBLIC_EAS_PROJECT_ID;
  return fromConfig || fromEnv || null;
}

/** Where a tapped notification should take the user. Ids only; unknown kinds open the inbox. */
export function routeForNotification(data: Record<string, unknown> | null | undefined): string {
  const type = typeof data?.entity_type === 'string' ? data.entity_type : null;
  const id = typeof data?.entity_id === 'string' && /^[0-9a-f-]{36}$/i.test(data.entity_id) ? data.entity_id : null;
  if (id && type === 'alert') return `/alerts/${id}`;
  if (id && type === 'incident') return `/incidents/${id}`;
  if (id && type === 'work_order') return `/work-orders/${id}`;
  return '/notifications';
}

let handlerInstalled = false;
export function installForegroundHandler(): void {
  if (handlerInstalled || Platform.OS === 'web') return;
  handlerInstalled = true;
  Notifications.setNotificationHandler({
    handleNotification: async () => ({
      shouldShowBanner: true,
      shouldShowList: true,
      shouldPlaySound: true,
      shouldSetBadge: false,
    }),
  });
}

async function ensureAndroidChannels(): Promise<void> {
  if (Platform.OS !== 'android') return;
  const privateVisibility = AndroidNotificationVisibility.PRIVATE;
  await Notifications.setNotificationChannelAsync('critical', {
    name: 'Critical alerts',
    importance: AndroidImportance.MAX,
    lockscreenVisibility: privateVisibility,
  });
  await Notifications.setNotificationChannelAsync('incidents', {
    name: 'Incidents',
    importance: AndroidImportance.HIGH,
    lockscreenVisibility: privateVisibility,
  });
  await Notifications.setNotificationChannelAsync('maintenance', {
    name: 'Maintenance reminders',
    importance: AndroidImportance.DEFAULT,
    lockscreenVisibility: privateVisibility,
  });
}

/** Register this device for the signed-in user. Safe to call on every sign-in. */
export async function registerForPush(askPermission: boolean): Promise<PushStatus> {
  if (Platform.OS === 'web') return { state: 'unsupported', reason: 'Push is not available in the web preview.' };
  if (!Device.isDevice) {
    return { state: 'unsupported', reason: 'Push needs a physical device (not a simulator or emulator).' };
  }
  const projectId = easProjectId();
  if (!projectId) {
    return {
      state: 'not_configured',
      reason: 'This build has no EAS project id, so it cannot get a push token. See docs/MOBILE.md.',
    };
  }
  try {
    await ensureAndroidChannels();
    let { status } = await Notifications.getPermissionsAsync();
    if (status !== 'granted' && askPermission) status = (await Notifications.requestPermissionsAsync()).status;
    if (status !== 'granted') {
      return { state: 'denied', reason: 'Notifications are turned off for this app in system settings.' };
    }
    const { data: token } = await Notifications.getExpoPushTokenAsync({ projectId });
    const result = await api<Registration>('/notifications/devices', {
      method: 'POST',
      body: {
        token,
        platform: Platform.OS === 'ios' ? 'ios' : 'android',
        app_version: Constants.expoConfig?.version ?? null,
      },
    });
    await secureSet(PUSH_TOKEN_KEY, token);
    return { state: 'registered', serverEnabled: result.push_enabled, tokenHint: result.device.token_hint };
  } catch (err) {
    return { state: 'error', reason: err instanceof Error ? err.message : 'Push registration failed' };
  }
}

/** Called on sign-out, while the session is still valid, so the device stops receiving pushes. */
export async function unregisterPush(): Promise<void> {
  const token = await secureGet(PUSH_TOKEN_KEY);
  if (!token) return;
  try {
    await api('/notifications/devices/unregister', { method: 'POST', body: { token }, timeoutMs: 5000 });
  } finally {
    await secureDelete(PUSH_TOKEN_KEY);
  }
}

export async function markNotificationRead(data: Record<string, unknown> | null | undefined): Promise<void> {
  const id = data?.notification_id;
  if (typeof id !== 'string') return;
  try {
    await api(`/notifications/${id}/read`, { method: 'POST' });
  } catch {
    // Not critical: the inbox still shows it as unread.
  }
}
