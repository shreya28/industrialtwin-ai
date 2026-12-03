/** Account, sites, push notification status, server status and sign-out. */
import { Stack } from 'expo-router';
import { useState } from 'react';
import { Linking, Platform, ScrollView, StyleSheet, Text } from 'react-native';

import { usePushStatus } from '@/components/push-bridge';
import { StatusCard } from '@/components/status-card';
import { Badge, Button, Card, KeyValue, SectionTitle, textStyles } from '@/components/ui';
import { Colors, Spacing } from '@/constants/theme';
import { API_BASE_URL } from '@/lib/api';
import { useAuth, useMe } from '@/lib/auth';
import { formatDateTime } from '@/lib/format';
import type { PushStatus } from '@/lib/push';

function pushText(s: PushStatus | null): { label: string; detail: string; tone: 'success' | 'warning' | 'neutral' | 'danger' } {
  if (!s) return { label: 'Checking', detail: 'Registering this device…', tone: 'neutral' };
  switch (s.state) {
    case 'registered':
      return s.serverEnabled
        ? { label: 'On', detail: `This device (${s.tokenHint}) receives critical alerts, incidents and maintenance reminders.`, tone: 'success' }
        : {
            label: 'Registered',
            detail: 'This device is registered, but the server has push delivery turned off (NOTIFICATION_CHANNELS). Notifications still appear in the inbox.',
            tone: 'warning',
          };
    case 'denied':
      return { label: 'Off', detail: s.reason, tone: 'warning' };
    case 'not_configured':
    case 'unsupported':
      return { label: 'Unavailable', detail: s.reason, tone: 'neutral' };
    default:
      return { label: 'Error', detail: s.reason, tone: 'danger' };
  }
}

export default function SettingsScreen() {
  const me = useMe();
  const { state, signOut } = useAuth();
  const [push, requestPush] = usePushStatus();
  const [busy, setBusy] = useState<string | null>(null);
  const p = pushText(push);
  const expires = state.status === 'signed_in' ? new Date(state.expiresAt).toISOString() : null;

  return (
    <ScrollView style={styles.screen} contentContainerStyle={styles.content}>
      <Stack.Screen options={{ title: 'Account' }} />
      <Card>
        <Text style={textStyles.title}>{me.user.name}</Text>
        <Text style={textStyles.muted}>{me.user.email}</Text>
        <KeyValue label="Role" value={me.user.role_label} />
        <KeyValue label="Organisation" value={me.organization.name} />
        <KeyValue label="Session ends" value={formatDateTime(expires)} />
      </Card>

      <SectionTitle>Sites</SectionTitle>
      <Card>
        {me.all_sites ? <Text style={textStyles.muted}>All sites in the organisation</Text> : null}
        {me.sites.map((s) => (
          <KeyValue key={s.id} label={s.code} value={s.archived ? `${s.name} (archived, read-only)` : s.name} />
        ))}
        {!me.sites.length ? <Text style={textStyles.muted}>No sites assigned.</Text> : null}
      </Card>

      <SectionTitle right={<Badge label={p.label} tone={p.tone} />}>Push notifications</SectionTitle>
      <Card>
        <Text style={textStyles.body}>{p.detail}</Text>
        <Text style={textStyles.muted}>Lock-screen notifications never include machine or incident details — open the app to see them.</Text>
        {push?.state === 'denied' && Platform.OS !== 'web' ? (
          <Button label="Open system settings" variant="secondary" onPress={() => void Linking.openSettings()} />
        ) : null}
        {push && push.state !== 'registered' && push.state !== 'unsupported' && push.state !== 'not_configured' ? (
          <Button
            label="Try again"
            variant="secondary"
            busy={busy === 'push'}
            onPress={async () => {
              setBusy('push');
              await requestPush(true);
              setBusy(null);
            }}
          />
        ) : null}
      </Card>

      <SectionTitle>Server</SectionTitle>
      <StatusCard />
      <Text style={textStyles.mono}>{API_BASE_URL}</Text>

      <Button
        label="Sign out"
        variant="danger"
        busy={busy === 'signout'}
        onPress={async () => {
          setBusy('signout');
          await signOut();
        }}
        style={{ marginTop: Spacing.three }}
      />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: Colors.background },
  content: { padding: Spacing.three, gap: Spacing.three, paddingBottom: Spacing.five },
});
