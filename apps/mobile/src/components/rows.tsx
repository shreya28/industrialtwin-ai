/** List rows shared by the lists and the dashboard. */
import { router } from 'expo-router';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Icon } from '@/components/icon';
import { Badge, priorityTone, severityTone, stateTone } from '@/components/ui';
import { Colors, Fonts, Radius, Spacing } from '@/constants/theme';
import { dueLabel, formatNumber, timeAgo, titleCase } from '@/lib/format';
import type { Alert, IncidentSummary, MachineSummary, WorkOrderSummary } from '@/lib/types';

function Row({
  onPress,
  label,
  children,
}: {
  onPress: () => void;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={label}
      style={({ pressed }) => [styles.row, pressed && { opacity: 0.7 }]}>
      <View style={styles.body}>{children}</View>
      <Icon name="chevron" size={14} color={Colors.textSecondary} />
    </Pressable>
  );
}

export function MachineRow({ m }: { m: MachineSummary }) {
  const temp = m.latest?.metrics.temperature_c;
  const vib = m.latest?.metrics.vibration_mm_s;
  return (
    <Row
      onPress={() => router.push(`/machines/${m.id}`)}
      label={`${m.machine_id} ${m.name}, ${m.state}, site ${m.factory_id}`}>
      <View style={styles.top}>
        <Text style={styles.title} numberOfLines={1}>
          {m.machine_id} · {m.name}
        </Text>
        <Badge label={m.state} tone={stateTone(m.state)} />
      </View>
      <Text style={styles.meta} numberOfLines={1}>
        {m.factory_id} · {titleCase(m.machine_type)} · {formatNumber(temp, 1, '°C')} · {formatNumber(vib, 2, 'mm/s')}
      </Text>
      {m.reasons.length ? (
        <Text style={styles.reason} numberOfLines={1}>
          {m.reasons[0]}
        </Text>
      ) : null}
    </Row>
  );
}

export function AlertRow({ a }: { a: Alert }) {
  return (
    <Row
      onPress={() => router.push(`/alerts/${a.id}`)}
      label={`${a.severity} alert, ${a.title}, ${a.machine_tag}, ${a.status}`}>
      <View style={styles.top}>
        <Badge label={a.severity} tone={severityTone(a.severity)} />
        <Badge label={a.status} tone={stateTone(a.status)} />
        <Text style={styles.time}>{timeAgo(a.last_seen_at)}</Text>
      </View>
      <Text style={styles.title} numberOfLines={2}>
        {a.title}
      </Text>
      <Text style={styles.meta} numberOfLines={1}>
        {a.machine_tag} · {a.machine_name}
        {a.simulated ? ' · simulated' : ''}
      </Text>
    </Row>
  );
}

export function IncidentRow({ i }: { i: IncidentSummary }) {
  return (
    <Row
      onPress={() => router.push(`/incidents/${i.id}`)}
      label={`Incident ${i.number}, ${i.title}, ${i.severity}, ${i.status}`}>
      <View style={styles.top}>
        <Text style={styles.mono}>INC-{i.number}</Text>
        <Badge label={i.severity} tone={severityTone(i.severity)} />
        <Badge label={titleCase(i.status)} tone={stateTone(i.status)} />
      </View>
      <Text style={styles.title} numberOfLines={2}>
        {i.title}
      </Text>
      <Text style={styles.meta} numberOfLines={1}>
        {i.machine_tag} · opened {timeAgo(i.opened_at)} · {i.assignee ? i.assignee.name : 'unassigned'}
      </Text>
    </Row>
  );
}

export function WorkOrderRow({ w }: { w: WorkOrderSummary }) {
  return (
    <Row
      onPress={() => router.push(`/work-orders/${w.id}`)}
      label={`Work order ${w.number}, ${w.title}, ${w.priority} priority, ${w.status}${w.overdue ? ', overdue' : ''}`}>
      <View style={styles.top}>
        <Text style={styles.mono}>WO-{w.number}</Text>
        <Badge label={w.priority} tone={priorityTone(w.priority)} />
        <Badge label={titleCase(w.status)} tone={stateTone(w.status)} />
        {w.overdue ? <Badge label="overdue" tone="danger" /> : null}
      </View>
      <Text style={styles.title} numberOfLines={2}>
        {w.title}
      </Text>
      <Text style={styles.meta} numberOfLines={1}>
        {w.machine_tag} · {w.status === 'completed' || w.status === 'cancelled' ? titleCase(w.status) : dueLabel(w.due_at)} ·{' '}
        {w.assignee ? w.assignee.name : 'unassigned'}
      </Text>
    </Row>
  );
}

const styles = StyleSheet.create({
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: Spacing.two,
    padding: Spacing.three,
    backgroundColor: Colors.surface,
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: Radius.lg,
    minHeight: 64,
  },
  body: { flex: 1, gap: 4 },
  top: { flexDirection: 'row', alignItems: 'center', gap: Spacing.two, flexWrap: 'wrap' },
  title: { color: Colors.text, fontSize: 15, fontWeight: '600', flexShrink: 1 },
  meta: { color: Colors.textSecondary, fontSize: 12 },
  reason: { color: Colors.warning, fontSize: 12 },
  time: { color: Colors.textSecondary, fontSize: 12, marginLeft: 'auto' },
  mono: { color: Colors.textSecondary, fontSize: 12, fontFamily: Fonts?.mono },
});
