/**
 * Read-only response cache for offline and poor-network use.
 *
 * Only GET responses the screens choose to cache are stored, keyed by user id + path, so one
 * person's data is never shown to another after a sign-out/sign-in on the same device. The
 * whole cache is wiped on sign-out. Entries carry the time they were fetched so screens can
 * label stale data. Nothing secret (tokens, Copilot conversations) is ever cached.
 */
import AsyncStorage from '@react-native-async-storage/async-storage';

const PREFIX = 'itw-cache:v1:';
const MAX_AGE_MS = 7 * 24 * 3600 * 1000;

export type CacheEntry<T> = { data: T; fetchedAt: number };

function key(scope: string, path: string): string {
  return `${PREFIX}${scope}:${path}`;
}

export async function cacheRead<T>(scope: string, path: string): Promise<CacheEntry<T> | null> {
  try {
    const raw = await AsyncStorage.getItem(key(scope, path));
    if (!raw) return null;
    const entry = JSON.parse(raw) as CacheEntry<T>;
    if (typeof entry.fetchedAt !== 'number' || Date.now() - entry.fetchedAt > MAX_AGE_MS) {
      return null;
    }
    return entry;
  } catch {
    return null;
  }
}

export async function cacheWrite<T>(scope: string, path: string, data: T): Promise<void> {
  try {
    const entry: CacheEntry<T> = { data, fetchedAt: Date.now() };
    await AsyncStorage.setItem(key(scope, path), JSON.stringify(entry));
  } catch {
    // A full or unavailable store only costs the offline copy.
  }
}

/** Forget one entry (the record is gone or no longer visible to this user). */
export async function cacheRemove(scope: string, path: string): Promise<void> {
  try {
    await AsyncStorage.removeItem(key(scope, path));
  } catch {
    // ignore
  }
}

export async function cacheClear(): Promise<void> {
  try {
    const keys = await AsyncStorage.getAllKeys();
    const ours = keys.filter((k) => k.startsWith(PREFIX));
    if (ours.length) await AsyncStorage.multiRemove(ours);
  } catch {
    // ignore
  }
}
