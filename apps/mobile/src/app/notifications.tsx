/** In-app notification inbox (the same records the web app shows); tap to open the record. */
import { router, Stack } from 'expo-router';
import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { ChipRow, ListScreen } from '@/components/list-screen';
import { Badge, Button, Chip, severityTone, textStyles } from '@/components/ui';
import { Colors, Radius, Spacing } from '@/constants/theme';
import { api, describeError } from '@/lib/api';
import { formatDateTime, timeAgo } from '@/lib/format';
import { useLiveEvent } from '@/lib/live';
import { routeForNotification } from '@/lib/push';
import type { NotificationItem, Page } from '@/lib/types';
import { useResource } from '@/lib/use-resource';

export default function NotificationsScreen() {
  const [unreadOnly, setUnreadOnly] = useState(false);
  const res = useResource<Page<NotificationItem>>('/notifications', { query: { unread_only: unreadOnly, limit: 100 } });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useLiveEvent('notifications', () => void res.reload());

  const markRead = (n: NotificationItem) => {
    if (n.read_at) return;
    api<NotificationItem>(`/notifications/${n.id}/read`, { method: 'POST' }).catch(() => {});
    if (res.data) {
      res.setData({
        ...res.data,
        items: res.data.items.map((x) => (x.id === n.id ? { ...x, read_at: new Date().toISOString() } : x)),
      });
    }
  };
  const open = (n: NotificationItem) => {
    markRead(n);
    const route = routeForNotification({ entity_type: n.entity_type, entity_id: n.entity_id });
    if (route !== '/notifications') router.push(route as never);
  };
  const readAll = async () => {
    setBusy(true);
    setError(null);
    try {
      await api('/notifications/read-all', { method: 'POST' });
      await res.reload();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };
  const unread = res.data?.items.filter((n) => !n.read_at).length ?? 0;

  return (
    <>
      <Stack.Screen options={{ title: 'Notifications' }} />
      <ListScreen
        res={res}
        noun="notifications"
        keyOf={(n) => n.id}
        emptyTitle={unreadOnly ? 'No unread notifications' : 'No notifications yet'}
        emptyBody="Critical alerts, incidents and maintenance reminders for your sites appear here."
        renderItem={(n) => (
          <Pressable
            onPress={() => open(n)}
            accessibilityRole="button"
            accessibilityLabel={`${n.read_at ? '' : 'Unread. '}${n.title}. ${n.body}`}
            style={({ pressed }) => [styles.row, !n.read_at && styles.unread, pressed && { opacity: 0.7 }]}>
            <View style={styles.top}>
              <Badge label={n.severity} tone={severityTone(n.severity)} />
              <Text style={textStyles.mono}>{timeAgo(n.created_at)}</Text>
            </View>
            <Text style={textStyles.strong}>{n.title}</Text>
            <Text style={textStyles.muted}>{n.body}</Text>
            <Text style={textStyles.mono}>{formatDateTime(n.created_at)}</Text>
          </Pressable>
        )}
        header={
          <>
            <ChipRow>
              <Chip label="All" selected={!unreadOnly} onPress={() => setUnreadOnly(false)} />
              <Chip label="Unread" selected={unreadOnly} onPress={() => setUnreadOnly(true)} />
            </ChipRow>
            {unread ? <Button label="Mark all as read" variant="secondary" onPress={() => void readAll()} busy={busy} /> : null}
            {error ? <Text style={styles.error}>{error}</Text> : null}
          </>
        }
      />
    </>
  );
}

const styles = StyleSheet.create({
  row: {
    padding: Spacing.three,
    gap: 4,
    backgroundColor: Colors.surface,
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: Radius.lg,
  },
  unread: { borderLeftWidth: 4, borderLeftColor: Colors.accent },
  top: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  error: { color: Colors.danger, fontSize: 13 },
});
