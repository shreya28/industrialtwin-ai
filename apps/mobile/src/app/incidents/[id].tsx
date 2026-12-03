/** One incident: status, linked alerts and work orders, history, status changes and notes. */
import { router, Stack, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { EventList, NoteComposer, TextArea } from '@/components/events';
import { AlertRow } from '@/components/rows';
import { StatusBanner } from '@/components/status-banner';
import {
  Badge,
  Button,
  Card,
  Chip,
  ErrorView,
  KeyValue,
  LoadingView,
  priorityTone,
  SectionTitle,
  severityTone,
  stateTone,
  textStyles,
} from '@/components/ui';
import { Colors, Spacing } from '@/constants/theme';
import { api } from '@/lib/api';
import { useMe } from '@/lib/auth';
import { formatDateTime, titleCase } from '@/lib/format';
import { can, INCIDENT_TRANSITIONS } from '@/lib/permissions';
import type { IncidentDetail } from '@/lib/types';
import { useAction } from '@/lib/use-action';
import { useResource } from '@/lib/use-resource';

export default function IncidentScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const me = useMe();
  const res = useResource<IncidentDetail>(id ? `/incidents/${id}` : null, { cache: true });
  const action = useAction();
  const [next, setNext] = useState<string | null>(null);
  const [note, setNote] = useState('');
  const [rootCause, setRootCause] = useState('');
  const [resolution, setResolution] = useState('');
  const inc = res.data;

  if (!inc) {
    return (
      <View style={styles.screen}>
        <Stack.Screen options={{ title: 'Incident' }} />
        {res.loading ? (
          <LoadingView />
        ) : (
          <ErrorView
            message={res.errorStatus === 404 ? 'This incident does not exist or is not on one of your sites.' : (res.error ?? 'Not found')}
            onRetry={res.reload}
          />
        )}
      </View>
    );
  }

  const canManage = can(me, 'incidents.manage');
  const canNote = can(me, 'notes.add') && inc.status !== 'closed';
  const transitions = INCIDENT_TRANSITIONS[inc.status] ?? [];
  const needsResolution = next === 'resolved';

  const changeStatus = () =>
    action.run('status', async () => {
      const body: Record<string, string> = { status: next! };
      if (note.trim()) body.note = note.trim();
      if (rootCause.trim()) body.root_cause = rootCause.trim();
      if (resolution.trim()) body.resolution = resolution.trim();
      res.setData(await api<IncidentDetail>(`/incidents/${inc.id}/status`, { method: 'POST', body }));
      setNext(null);
      setNote('');
      setRootCause('');
      setResolution('');
    });
  const takeIt = () =>
    action.run('assign', async () => {
      res.setData(await api<IncidentDetail>(`/incidents/${inc.id}/assign`, { method: 'POST', body: { assignee_id: me.user.id } }));
    });

  return (
    <ScrollView
      style={styles.screen}
      contentContainerStyle={styles.content}
      keyboardShouldPersistTaps="handled"
      refreshControl={<RefreshControl refreshing={res.refreshing} onRefresh={res.reload} tintColor={Colors.accent} />}>
      <Stack.Screen options={{ title: `INC-${inc.number}` }} />
      <StatusBanner stale={res.stale} fetchedAt={res.fetchedAt} />
      <Card>
        <View style={styles.badges}>
          <Badge label={inc.severity} tone={severityTone(inc.severity)} />
          <Badge label={titleCase(inc.status)} tone={stateTone(inc.status)} />
        </View>
        <Text style={textStyles.title} accessibilityRole="header">
          {inc.title}
        </Text>
        <Text style={textStyles.body} selectable>
          {inc.description}
        </Text>
        <Button label={`${inc.machine_tag} · ${inc.machine_name}`} variant="secondary" onPress={() => router.push(`/machines/${inc.asset_id}`)} />
      </Card>

      <Card>
        <KeyValue label="Opened" value={`${formatDateTime(inc.opened_at)} · ${inc.created_by?.name ?? 'System'}`} />
        <KeyValue label="Assignee" value={inc.assignee?.name ?? 'Unassigned'} />
        {inc.resolved_at ? <KeyValue label="Resolved" value={formatDateTime(inc.resolved_at)} /> : null}
        {inc.root_cause ? <KeyValue label="Root cause" value={inc.root_cause} /> : null}
        {inc.resolution ? <KeyValue label="Resolution" value={inc.resolution} /> : null}
        {canManage && !inc.assignee && inc.status !== 'closed' ? (
          <Button label="Assign to me" variant="secondary" onPress={() => void takeIt()} busy={action.busy === 'assign'} disabled={!!action.busy} />
        ) : null}
      </Card>

      {canManage && transitions.length ? (
        <>
          <SectionTitle>Update status</SectionTitle>
          <Card>
            <View style={styles.badges}>
              {transitions.map((s) => (
                <Chip key={s} label={titleCase(s)} selected={next === s} onPress={() => setNext(next === s ? null : s)} />
              ))}
            </View>
            {next ? (
              <>
                {needsResolution ? (
                  <>
                    <TextArea value={resolution} onChange={setResolution} placeholder="Resolution (required)" label="Resolution" />
                    <TextArea value={rootCause} onChange={setRootCause} placeholder="Root cause (optional)" label="Root cause" />
                  </>
                ) : null}
                <TextArea value={note} onChange={setNote} placeholder="Note (optional)" label="Note for this status change" />
                <Button
                  label={`Mark ${titleCase(next).toLowerCase()}`}
                  onPress={() => void changeStatus()}
                  busy={action.busy === 'status'}
                  disabled={!!action.busy || (needsResolution && !resolution.trim())}
                />
              </>
            ) : null}
          </Card>
        </>
      ) : null}
      {!canManage && inc.status !== 'closed' ? (
        <Text style={textStyles.muted}>Your role ({me.user.role_label}) cannot change incident status.</Text>
      ) : null}
      {action.error ? (
        <Text style={styles.error} accessibilityLiveRegion="assertive">
          {action.error}
        </Text>
      ) : null}

      {inc.alerts.length ? (
        <>
          <SectionTitle>{`Alerts (${inc.alerts.length})`}</SectionTitle>
          <View style={styles.list}>
            {inc.alerts.map((a) => (
              <AlertRow key={a.id} a={a} />
            ))}
          </View>
        </>
      ) : null}

      {inc.work_orders.length ? (
        <>
          <SectionTitle>Work orders</SectionTitle>
          <View style={styles.list}>
            {inc.work_orders.map((w) => (
              <Card key={w.id}>
                <View style={styles.badges}>
                  <Text style={textStyles.mono}>WO-{w.number}</Text>
                  <Badge label={w.priority} tone={priorityTone(w.priority)} />
                  <Badge label={titleCase(w.status)} tone={stateTone(w.status)} />
                </View>
                <Text style={textStyles.strong}>{w.title}</Text>
                <Button label="Open work order" variant="secondary" onPress={() => router.push(`/work-orders/${w.id}`)} />
              </Card>
            ))}
          </View>
        </>
      ) : null}

      <SectionTitle>History and notes</SectionTitle>
      {canNote ? (
        <NoteComposer
          onSubmit={async (text) => {
            res.setData(await api<IncidentDetail>(`/incidents/${inc.id}/notes`, { method: 'POST', body: { note: text } }));
          }}
        />
      ) : null}
      <Card>
        <EventList events={inc.events} />
      </Card>

      <Button
        label="Ask Copilot about this incident"
        variant="secondary"
        onPress={() =>
          router.push({ pathname: '/copilot', params: { incident_id: inc.id, machine_id: inc.asset_id, label: `INC-${inc.number} ${inc.title}` } })
        }
      />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: Colors.background },
  content: { padding: Spacing.three, gap: Spacing.three, paddingBottom: Spacing.five },
  badges: { flexDirection: 'row', gap: Spacing.two, flexWrap: 'wrap', alignItems: 'center' },
  list: { gap: Spacing.two },
  error: { color: Colors.danger, fontSize: 13 },
});
