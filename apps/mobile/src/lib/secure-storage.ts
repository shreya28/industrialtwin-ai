/**
 * Where the session token lives.
 *
 * iOS: Keychain, Android: Keystore-backed encrypted storage (expo-secure-store), readable only
 * after the device is first unlocked and never synced to backups of other devices.
 * Web (development preview only): sessionStorage, cleared when the tab closes — the web build
 * of this app is not a supported product surface; the real web app uses an httpOnly cookie.
 */
import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';

const OPTIONS: SecureStore.SecureStoreOptions = {
  keychainAccessible: SecureStore.AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY,
};

export async function secureGet(key: string): Promise<string | null> {
  if (Platform.OS === 'web') {
    try {
      return globalThis.sessionStorage?.getItem(key) ?? null;
    } catch {
      return null;
    }
  }
  return SecureStore.getItemAsync(key, OPTIONS);
}

export async function secureSet(key: string, value: string): Promise<void> {
  if (Platform.OS === 'web') {
    try {
      globalThis.sessionStorage?.setItem(key, value);
    } catch {
      // Storage blocked: the session simply won't survive a reload.
    }
    return;
  }
  await SecureStore.setItemAsync(key, value, OPTIONS);
}

export async function secureDelete(key: string): Promise<void> {
  if (Platform.OS === 'web') {
    try {
      globalThis.sessionStorage?.removeItem(key);
    } catch {
      // ignore
    }
    return;
  }
  await SecureStore.deleteItemAsync(key, OPTIONS);
}
