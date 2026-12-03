/** One alert: what fired, what to do, and acknowledge / resolve / open an incident if allowed. */
import { router, Stack, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { TextArea } from '@/components/events';
import { StatusBanner } from '@/components/status-banner';
import { Badge, Button, Card, ErrorView, KeyValue, LoadingView, SectionTitle, severityTone, stateTone, textStyles } from '@/components/ui';
import { Colors, Spacing } from '@/constants/theme';
import { api } from '@/lib/api';
import { useMe } from '@/lib/auth';
import { formatDateTime, timeAgo, titleCase } from '@/lib/format';
import { can } from '@/lib/permissions';
import type { Alert, IncidentSummary } from '@/lib/types';
import { useAction } from '@/lib/use-action';
import { useResource } from '@/lib/use-resource';

export default function AlertScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const me = useMe();
  const res = useResource<Alert>(id ? `/alerts/${id}` : null, { cache: true });
  const action = useAction();
  const [note, setNote] = useState('');
  const a = res.data;

  if (!a) {
    return (
      <View style={styles.screen}>
        <Stack.Screen options={{ title: 'Alert' }} />
        {res.loading ? (
          <LoadingView />
        ) : (
          <ErrorView message={res.errorStatus === 404 ? 'This alert does not exist or is not on one of your sites.' : (res.error ?? 'Not found')} onRetry={res.reload} />
        )}
      </View>
    );
  }

  const canRespond = can(me, 'alerts.respond');
  const canOpenIncident = can(me, 'incidents.create');
  const body = note.trim() ? { note: note.trim() } : {};
  const respond = (verb: 'acknowledge' | 'resolve') =>
    action.run(verb, async () => {
      res.setData(await api<Alert>(`/alerts/${a.id}/${verb}`, { method: 'POST', body }));
      setNote('');
    });
  const openIncident = () =>
    action.run('incident', async () => {
      const incident = await api<IncidentSummary>(`/alerts/${a.id}/incident`, { method: 'POST', body: {} });
      await res.reload();
      router.push(`/incidents/${incident.id}`);
    });

  return (
    <ScrollView
      style={styles.screen}
      contentContainerStyle={styles.content}
      refreshControl={<RefreshControl refreshing={res.refreshing} onRefresh={res.reload} tintColor={Colors.accent} />}>
      <Stack.Screen options={{ title: a.machine_tag }} />
      <StatusBanner stale={res.stale} fetchedAt={res.fetchedAt} />
      <Card>
        <View style={styles.badges}>
          <Badge label={a.severity} tone={severityTone(a.severity)} />
          <Badge label={a.status} tone={stateTone(a.status)} />
          {a.simulated ? <Badge label="simulated" /> : null}
        </View>
        <Text style={textStyles.title} accessibilityRole="header">
          {a.title}
        </Text>
        <Text style={textStyles.body} selectable>
          {a.description}
        </Text>
        <Button label={`${a.machine_tag} · ${a.machine_name}`} variant="secondary" onPress={() => router.push(`/machines/${a.asset_id}`)} />
      </Card>

      <SectionTitle>Recommended action</SectionTitle>
      <Card>
        <Text style={textStyles.body} selectable>
          {a.recommended_action || 'No recommendation recorded for this rule.'}
        </Text>
      </Card>

      <SectionTitle>Details</SectionTitle>
      <Card>
        <KeyValue label="Rule" value={titleCase(a.rule)} />
        <KeyValue label="First seen" value={formatDateTime(a.first_seen_at)} />
        <KeyValue label="Last seen" value={`${formatDateTime(a.last_seen_at)} (${timeAgo(a.last_seen_at)})`} />
        <KeyValue label="Occurrences" value={String(a.occurrences)} />
        {a.acknowledged_at ? (
          <KeyValue label="Acknowledged" value={`${formatDateTime(a.acknowledged_at)} · ${a.acknowledged_by?.name ?? '—'}`} />
        ) : null}
        {a.resolved_at ? <KeyValue label="Resolved" value={`${formatDateTime(a.resolved_at)} · ${titleCase(a.resolution ?? '')}`} /> : null}
      </Card>

      {a.incident ? (
        <Button label={`Incident INC-${a.incident.number} (${titleCase(a.incident.status)})`} variant="secondary" onPress={() => router.push(`/incidents/${a.incident!.id}`)} />
      ) : null}

      {a.status !== 'resolved' && canRespond ? (
        <>
          <SectionTitle>Respond</SectionTitle>
          <Card>
            <TextArea value={note} onChange={setNote} placeholder="Note (optional)" label="Note for this response" />
            {a.status === 'active' ? (
              <Button label="Acknowledge" onPress={() => void respond('acknowledge')} busy={action.busy === 'acknowledge'} disabled={!!action.busy} />
            ) : null}
            <Button
              label="Resolve manually"
              variant="secondary"
              onPress={() => void respond('resolve')}
              busy={action.busy === 'resolve'}
              disabled={!!action.busy}
              accessibilityHint="If the condition is still present, a new alert is raised on the next evaluation"
            />
          </Card>
        </>
      ) : null}
      {a.status !== 'resolved' && !canRespond ? (
        <Text style={textStyles.muted}>Your role ({me.user.role_label}) can view alerts but not respond to them.</Text>
      ) : null}

      {!a.incident && a.status !== 'resolved' && canOpenIncident ? (
        <Button label="Open an incident" variant="secondary" onPress={() => void openIncident()} busy={action.busy === 'incident'} disabled={!!action.busy} />
      ) : null}

      {action.error ? (
        <Text style={styles.error} accessibilityLiveRegion="assertive">
          {action.error}
        </Text>
      ) : null}

      <Button
        label="Ask Copilot about this alert"
        variant="secondary"
        onPress={() => router.push({ pathname: '/copilot', params: { alert_id: a.id, machine_id: a.asset_id, label: a.title } })}
      />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: Colors.background },
  content: { padding: Spacing.three, gap: Spacing.three, paddingBottom: Spacing.five },
  badges: { flexDirection: 'row', gap: Spacing.two, flexWrap: 'wrap' },
  error: { color: Colors.danger, fontSize: 13 },
});
