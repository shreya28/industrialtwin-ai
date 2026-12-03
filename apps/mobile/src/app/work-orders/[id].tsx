/** One work order: instructions, priority, due date, status changes, completion notes, history. */
import { router, Stack, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { EventList, NoteComposer, TextArea } from '@/components/events';
import { StatusBanner } from '@/components/status-banner';
import { Badge, Button, Card, Chip, ErrorView, KeyValue, LoadingView, priorityTone, SectionTitle, stateTone, textStyles } from '@/components/ui';
import { Colors, Spacing } from '@/constants/theme';
import { api } from '@/lib/api';
import { useMe } from '@/lib/auth';
import { dueLabel, formatDateTime, titleCase } from '@/lib/format';
import { can, WORK_ORDER_TRANSITIONS } from '@/lib/permissions';
import type { WorkOrderDetail } from '@/lib/types';
import { useAction } from '@/lib/use-action';
import { scheduleOptions } from '@/lib/schedule';
import { useResource } from '@/lib/use-resource';

export default function WorkOrderScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const me = useMe();
  const res = useResource<WorkOrderDetail>(id ? `/work-orders/${id}` : null, { cache: true });
  const action = useAction();
  const [next, setNext] = useState<string | null>(null);
  const [note, setNote] = useState('');
  const [completion, setCompletion] = useState('');
  const [schedule, setSchedule] = useState<number | null>(null);
  const wo = res.data;

  if (!wo) {
    return (
      <View style={styles.screen}>
        <Stack.Screen options={{ title: 'Work order' }} />
        {res.loading ? (
          <LoadingView />
        ) : (
          <ErrorView
            message={res.errorStatus === 404 ? 'This work order does not exist or is not on one of your sites.' : (res.error ?? 'Not found')}
            onRetry={res.reload}
          />
        )}
      </View>
    );
  }

  const canManage = can(me, 'work_orders.manage');
  const canNote = can(me, 'notes.add');
  const transitions = WORK_ORDER_TRANSITIONS[wo.status] ?? [];
  const options = scheduleOptions();
  const missing = (next === 'completed' && !completion.trim()) || (next === 'scheduled' && schedule === null);

  const changeStatus = () =>
    action.run('status', async () => {
      const body: Record<string, string> = { status: next! };
      if (note.trim()) body.note = note.trim();
      if (next === 'completed') body.completion_notes = completion.trim();
      if (next === 'scheduled' && schedule !== null) body.scheduled_for = options[schedule].at.toISOString();
      res.setData(await api<WorkOrderDetail>(`/work-orders/${wo.id}/status`, { method: 'POST', body }));
      setNext(null);
      setNote('');
      setCompletion('');
      setSchedule(null);
    });
  const takeIt = () =>
    action.run('assign', async () => {
      res.setData(await api<WorkOrderDetail>(`/work-orders/${wo.id}/assign`, { method: 'POST', body: { assignee_id: me.user.id } }));
    });
  const done = wo.status === 'completed' || wo.status === 'cancelled';

  return (
    <ScrollView
      style={styles.screen}
      contentContainerStyle={styles.content}
      keyboardShouldPersistTaps="handled"
      refreshControl={<RefreshControl refreshing={res.refreshing} onRefresh={res.reload} tintColor={Colors.accent} />}>
      <Stack.Screen options={{ title: `WO-${wo.number}` }} />
      <StatusBanner stale={res.stale} fetchedAt={res.fetchedAt} />
      <Card>
        <View style={styles.badges}>
          <Badge label={`${wo.priority} priority`} tone={priorityTone(wo.priority)} />
          <Badge label={titleCase(wo.status)} tone={stateTone(wo.status)} />
          {wo.overdue ? <Badge label="overdue" tone="danger" /> : null}
        </View>
        <Text style={textStyles.title} accessibilityRole="header">
          {wo.title}
        </Text>
        <Button label={`${wo.machine_tag} · ${wo.machine_name}`} variant="secondary" onPress={() => router.push(`/machines/${wo.asset_id}`)} />
      </Card>

      <SectionTitle>Issue</SectionTitle>
      <Card>
        <Text style={textStyles.body} selectable>
          {wo.issue || 'No issue description.'}
        </Text>
      </Card>
      <SectionTitle>Instructions</SectionTitle>
      <Card>
        <Text style={textStyles.body} selectable>
          {wo.recommended_action || 'No instructions recorded.'}
        </Text>
      </Card>

      <Card>
        <KeyValue label="Due" value={done ? '—' : `${dueLabel(wo.due_at)}${wo.due_at ? ` (${formatDateTime(wo.due_at)})` : ''}`} />
        {wo.scheduled_for ? <KeyValue label="Scheduled for" value={formatDateTime(wo.scheduled_for)} /> : null}
        <KeyValue label="Assignee" value={wo.assignee?.name ?? 'Unassigned'} />
        <KeyValue label="Created" value={formatDateTime(wo.created_at)} />
        {wo.started_at ? <KeyValue label="Started" value={formatDateTime(wo.started_at)} /> : null}
        {wo.completed_at ? <KeyValue label="Completed" value={formatDateTime(wo.completed_at)} /> : null}
        {wo.completion_notes ? <KeyValue label="Completion notes" value={wo.completion_notes} /> : null}
        {wo.incident ? (
          <Button label={`Incident INC-${wo.incident.number}`} variant="secondary" onPress={() => router.push(`/incidents/${wo.incident!.id}`)} />
        ) : null}
        {canManage && !wo.assignee && !done ? (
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
            {next === 'scheduled' ? (
              <View style={styles.badges}>
                {options.map((o, i) => (
                  <Chip key={o.label} label={o.label} selected={schedule === i} onPress={() => setSchedule(i)} />
                ))}
              </View>
            ) : null}
            {next === 'completed' ? (
              <TextArea value={completion} onChange={setCompletion} placeholder="What was done (required)" label="Completion notes" />
            ) : null}
            {next ? (
              <>
                <TextArea value={note} onChange={setNote} placeholder="Note (optional)" label="Note for this status change" />
                <Button
                  label={`Mark ${titleCase(next).toLowerCase()}`}
                  onPress={() => void changeStatus()}
                  busy={action.busy === 'status'}
                  disabled={!!action.busy || missing}
                />
              </>
            ) : null}
          </Card>
        </>
      ) : null}
      {!canManage && !done ? (
        <Text style={textStyles.muted}>Your role ({me.user.role_label}) cannot change work-order status.</Text>
      ) : null}
      {action.error ? (
        <Text style={styles.error} accessibilityLiveRegion="assertive">
          {action.error}
        </Text>
      ) : null}

      <SectionTitle>History and notes</SectionTitle>
      {canNote ? (
        <NoteComposer
          onSubmit={async (text) => {
            res.setData(await api<WorkOrderDetail>(`/work-orders/${wo.id}/notes`, { method: 'POST', body: { note: text } }));
          }}
        />
      ) : null}
      <Card>
        <EventList events={wo.events} />
      </Card>
      <Button label="Machine maintenance history" variant="secondary" onPress={() => router.push({ pathname: '/maintenance', params: { machine_id: wo.asset_id, machine: wo.machine_tag } })} />
      <Button
        label="Ask Copilot about this work order"
        variant="secondary"
        onPress={() => router.push({ pathname: '/copilot', params: { work_order_id: wo.id, machine_id: wo.asset_id, label: `WO-${wo.number} ${wo.title}` } })}
      />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: Colors.background },
  content: { padding: Spacing.three, gap: Spacing.three, paddingBottom: Spacing.five },
  badges: { flexDirection: 'row', gap: Spacing.two, flexWrap: 'wrap', alignItems: 'center' },
  error: { color: Colors.danger, fontSize: 13 },
});
