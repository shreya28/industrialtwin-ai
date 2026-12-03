import { StyleSheet, Text, View } from 'react-native';

import { Icon } from '@/components/icon';
import { Colors, Spacing } from '@/constants/theme';
import { useAuth } from '@/lib/auth';
import { timeAgo } from '@/lib/format';
import { useLive } from '@/lib/live';
import { useOnline } from '@/lib/network';

type Props = {
  /** When the data on screen was fetched, and whether it is a fallback copy. */
  fetchedAt?: number | null;
  stale?: boolean;
  /** Screens that show live readings say so when the feed is down. */
  live?: boolean;
};

/** One line that says when what is on screen may be out of date — and why. */
export function StatusBanner({ fetchedAt = null, stale = false, live = false }: Props) {
  const online = useOnline();
  const { status } = useLive();
  const { state } = useAuth();
  const unverified = state.status === 'signed_in' && !state.verified;

  let message: string | null = null;
  let tone: 'warning' | 'danger' = 'warning';
  if (!online) {
    tone = 'danger';
    message = fetchedAt ? `Offline — showing data from ${timeAgo(new Date(fetchedAt).toISOString())}` : 'Offline';
  } else if (stale) {
    message = fetchedAt
      ? `Could not refresh — showing data from ${timeAgo(new Date(fetchedAt).toISOString())}`
      : 'Could not refresh';
  } else if (unverified) {
    message = 'Signed in offline — changes are disabled until the server is reachable';
  } else if (live && (status === 'reconnecting' || status === 'offline')) {
    message = 'Live updates paused — reconnecting…';
  } else if (live && status === 'unsupported') {
    message = 'Live updates are not available in the web preview';
  }
  if (!message) return null;

  return (
    <View
      style={[styles.banner, tone === 'danger' ? styles.danger : styles.warning]}
      accessibilityRole="alert"
      accessibilityLiveRegion="polite">
      <Icon name={online ? 'warning' : 'offline'} size={16} color={tone === 'danger' ? Colors.danger : Colors.warning} />
      <Text style={styles.text}>{message}</Text>
    </View>
  );
}

/** Small dot + label for the live feed, for headers. */
export function LiveIndicator() {
  const { status } = useLive();
  const color =
    status === 'live' ? Colors.success : status === 'connecting' || status === 'reconnecting' ? Colors.warning : Colors.textSecondary;
  const label =
    status === 'live'
      ? 'Live'
      : status === 'connecting'
        ? 'Connecting'
        : status === 'reconnecting'
          ? 'Reconnecting'
          : status === 'offline'
            ? 'Offline'
            : 'No live feed';
  return (
    <View style={styles.live} accessible accessibilityLabel={`Live updates: ${label}`}>
      <View style={[styles.dot, { backgroundColor: color }]} />
      <Text style={styles.liveText}>{label}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  banner: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: Spacing.two,
    paddingHorizontal: Spacing.three,
    paddingVertical: Spacing.two,
    borderRadius: 10,
    borderWidth: 1,
  },
  warning: { backgroundColor: 'rgba(245, 196, 81, 0.10)', borderColor: 'rgba(245, 196, 81, 0.35)' },
  danger: { backgroundColor: 'rgba(242, 102, 91, 0.10)', borderColor: 'rgba(242, 102, 91, 0.35)' },
  text: { color: Colors.text, fontSize: 13, flex: 1 },
  live: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  dot: { width: 8, height: 8, borderRadius: 4 },
  liveText: { color: Colors.textSecondary, fontSize: 12 },
});
