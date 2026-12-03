import { router, Stack, useLocalSearchParams } from 'expo-router';
import { useCallback, useMemo, useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { LineChart, type Point } from '@/components/line-chart';
import { StatusBanner } from '@/components/status-banner';
import {
  Badge,
  Button,
  Card,
  Chip,
  EmptyView,
  ErrorView,
  KeyValue,
  LoadingView,
  SectionTitle,
  severityTone,
  stateTone,
  textStyles,
} from '@/components/ui';
import { Colors, Spacing } from '@/constants/theme';
import { formatDateTime, formatNumber, formatPercent, timeAgo, titleCase } from '@/lib/format';
import { useLiveEvent } from '@/lib/live';
import type { LiveReading } from '@/lib/machines';
import type {
  MachineAnomalies,
  MachineDetail,
  MachineHealth,
  MetricKey,
  Metrics,
  Page,
  ReadingSeries,
  TimelineItem,
} from '@/lib/types';
import { useResource } from '@/lib/use-resource';

const METRIC_INFO: { key: MetricKey; label: string; unit: string; digits: number }[] = [
  { key: 'temperature_c', label: 'Temperature', unit: '°C', digits: 1 },
  { key: 'vibration_mm_s', label: 'Vibration', unit: 'mm/s', digits: 2 },
  { key: 'power_kw', label: 'Power', unit: 'kW', digits: 1 },
  { key: 'pressure_bar', label: 'Pressure', unit: 'bar', digits: 2 },
  { key: 'current_a', label: 'Current', unit: 'A', digits: 1 },
  { key: 'rpm', label: 'Speed', unit: 'rpm', digits: 0 },
  { key: 'utilization_pct', label: 'Utilisation', unit: '%', digits: 0 },
];

/** Window → bucket size, so each chart has ~120–170 points whatever the range. */
const RANGES = [
  { key: '1h', label: '1 h', minutes: 60, bucket: 30 },
  { key: '24h', label: '24 h', minutes: 24 * 60, bucket: 600 },
  { key: '7d', label: '7 days', minutes: 7 * 24 * 60, bucket: 3600 },
] as const;
type RangeKey = (typeof RANGES)[number]['key'];

const LIVE_POINTS_MAX = 600;

function windowStart(key: RangeKey): string {
  const minutes = RANGES.find((r) => r.key === key)!.minutes;
  return new Date(Date.now() - minutes * 60_000).toISOString();
}

export default function MachineScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const [range, setRange] = useState<RangeKey>('1h');
  const [metric, setMetric] = useState<MetricKey>('temperature_c');
  const [live, setLive] = useState<{ time: string; metrics: Metrics; state: string; reasons: string[] } | null>(null);
  const [livePoints, setLivePoints] = useState<{ t: number; metrics: Metrics }[]>([]);

  const spec = RANGES.find((r) => r.key === range)!;
  // The window start is fixed when the range changes or the user refreshes (not every render).
  const [start, setStart] = useState(() => windowStart('1h'));
  const selectRange = (key: RangeKey) => {
    setRange(key);
    setStart(windowStart(key));
    setLivePoints([]);
  };

  const detail = useResource<MachineDetail>(`/machines/${id}`, { cache: true });
  const readings = useResource<ReadingSeries>(`/machines/${id}/readings`, {
    query: { start, bucket_s: spec.bucket, limit: 5000 },
    cache: true,
    // The window start moves on every refresh; offline, show the last series for this range.
    cacheKey: `/machines/${id}/readings#${range}`,
  });
  const health = useResource<MachineHealth>(`/machines/${id}/health`, { cache: true });
  const anomalies = useResource<MachineAnomalies>(`/machines/${id}/anomalies`, { query: { hours: 168 }, cache: true });
  const timeline = useResource<Page<TimelineItem>>(`/operations/machines/${id}/timeline`, {
    query: { limit: 20 },
    cache: true,
  });

  useLiveEvent('readings', (m) => {
    const mine = ((m.items as LiveReading[]) ?? []).filter((r) => r.id === id);
    if (!mine.length) return;
    const last = mine[mine.length - 1];
    setLive({ time: last.time, metrics: last.metrics, state: last.state, reasons: last.reasons });
    if (range === '1h') {
      setLivePoints((prev) => [...prev, ...mine.map((r) => ({ t: Date.parse(r.time), metrics: r.metrics }))].slice(-LIVE_POINTS_MAX));
    }
  });
  useLiveEvent('state', (m) => {
    if (m.id === id) setLive((prev) => ({ time: prev?.time ?? new Date().toISOString(), metrics: prev?.metrics ?? {}, state: String(m.state), reasons: (m.reasons as string[]) ?? [] }));
  });
  useLiveEvent('predictions', (m) => {
    if (((m.items as { machine_id: string }[]) ?? []).some((p) => p.machine_id === id)) void health.reload();
  });

  const refresh = useCallback(() => {
    setLivePoints([]);
    setStart(windowStart(range)); // moves the history window to "now" and refetches it
    void Promise.all([detail.reload(), health.reload(), anomalies.reload(), timeline.reload()]);
  }, [range, detail, health, anomalies, timeline]);

  const info = METRIC_INFO.find((m) => m.key === metric)!;
  const points: Point[] = useMemo(() => {
    const base = (readings.data?.readings ?? []).map((r) => ({ t: Date.parse(r.time), v: r[metric] ?? null }));
    const lastT = base.length ? base[base.length - 1].t : 0;
    const extra = livePoints.filter((p) => p.t > lastT).map((p) => ({ t: p.t, v: p.metrics[metric] ?? null }));
    return [...base, ...extra];
  }, [readings.data, livePoints, metric]);

  const m = detail.data;
  const state = live?.state ?? m?.state;
  const reasons = live?.reasons ?? m?.reasons ?? [];
  const metrics = live?.metrics ?? m?.latest?.metrics ?? {};
  const lastAt = live?.time ?? m?.latest?.time ?? null;
  const limit = m?.limits[metric]?.alarm_high ?? null;

  if (detail.loading && !m) return <LoadingView />;
  if (!m) return <ErrorView message={detail.error ?? 'Machine not found'} onRetry={detail.reload} />;

  return (
    <ScrollView
      style={styles.screen}
      contentContainerStyle={styles.content}
      refreshControl={<RefreshControl refreshing={detail.refreshing || readings.refreshing} onRefresh={refresh} tintColor={Colors.accent} />}>
      <Stack.Screen options={{ title: m.machine_id }} />
      <View style={styles.titleRow}>
        <View style={{ flex: 1, gap: 4 }}>
          <Text style={textStyles.title} accessibilityRole="header">
            {m.name}
          </Text>
          <Text style={textStyles.muted}>
            {m.machine_id} · {m.factory_id} · {titleCase(m.machine_type)}
          </Text>
        </View>
        <Badge label={state ?? 'unknown'} tone={stateTone(state)} />
      </View>
      <StatusBanner stale={detail.stale || readings.stale} fetchedAt={readings.fetchedAt} live />
      {reasons.length ? (
        <Card style={styles.reasons}>
          {reasons.map((r) => (
            <Text key={r} style={styles.reasonText}>
              • {r}
            </Text>
          ))}
        </Card>
      ) : null}

      <SectionTitle right={<Text style={textStyles.mono}>{lastAt ? `updated ${timeAgo(lastAt)}` : 'no data yet'}</Text>}>
        Live sensors
      </SectionTitle>
      <View style={styles.metrics}>
        {METRIC_INFO.map((mi) => (
          <View key={mi.key} style={styles.metric} accessible accessibilityLabel={`${mi.label} ${formatNumber(metrics[mi.key], mi.digits, mi.unit)}`}>
            <Text style={textStyles.muted}>{mi.label}</Text>
            <Text style={styles.metricValue}>{formatNumber(metrics[mi.key], mi.digits, mi.unit)}</Text>
          </View>
        ))}
      </View>

      <SectionTitle>History</SectionTitle>
      <ScrollViewChips>
        {RANGES.map((r) => (
          <Chip key={r.key} label={r.label} selected={range === r.key} onPress={() => selectRange(r.key)} />
        ))}
      </ScrollViewChips>
      <ScrollViewChips>
        {METRIC_INFO.map((mi) => (
          <Chip key={mi.key} label={mi.label} selected={metric === mi.key} onPress={() => setMetric(mi.key)} />
        ))}
      </ScrollViewChips>
      <Card>
        {readings.loading && !readings.data ? (
          <LoadingView label="Loading history…" />
        ) : readings.error && !readings.data ? (
          <ErrorView message={readings.error} onRetry={readings.reload} />
        ) : (
          <LineChart points={points} label={`${info.label} (${spec.label})`} unit={info.unit} digits={info.digits} threshold={limit} />
        )}
        {limit !== null ? <Text style={textStyles.mono}>Dashed line: alarm limit {formatNumber(limit, info.digits, info.unit)}</Text> : null}
      </Card>

      <SectionTitle>Health and failure risk</SectionTitle>
      <Card>
        {health.data ? (
          <>
            <View style={styles.titleRow}>
              <Text style={styles.big}>{formatNumber(health.data.health_score, 0)}</Text>
              <Text style={textStyles.muted}>/ 100 health</Text>
              <View style={{ flex: 1 }} />
              <Badge label={titleCase(health.data.status)} tone={health.data.status === 'healthy' ? 'success' : health.data.status === 'watch' ? 'warning' : 'danger'} />
            </View>
            <Text style={textStyles.body}>{health.data.summary}</Text>
            <KeyValue label="Failure risk" value={`${titleCase(health.data.prediction.failure_risk_level)} (score ${formatPercent(health.data.prediction.failure_risk, 1)})`} />
            <KeyValue
              label="Remaining useful life"
              value={health.data.prediction.rul_hours === null ? '—' : `${health.data.prediction.rul_capped ? '> ' : ''}${formatNumber(health.data.prediction.rul_hours, 0, 'h')}`}
            />
            <KeyValue label="Confidence" value={titleCase(health.data.prediction.confidence)} />
            <KeyValue label="Predicted" value={timeAgo(health.data.prediction.created_at)} />
            {health.data.stale ? <Text style={styles.warn}>This prediction is out of date.</Text> : null}
            <Text style={textStyles.mono}>The risk score ranks machines; it is not a calibrated probability.</Text>
          </>
        ) : health.errorStatus === 404 ? (
          <Text style={textStyles.muted}>No prediction for this machine yet.</Text>
        ) : health.error ? (
          <ErrorView message={health.error} onRetry={health.reload} />
        ) : (
          <LoadingView />
        )}
      </Card>

      <SectionTitle right={<Text style={textStyles.mono}>last 7 days</Text>}>Anomalies</SectionTitle>
      {anomalies.data?.episodes.length ? (
        anomalies.data.episodes.slice(0, 10).map((e) => (
          <Card key={e.id}>
            <View style={styles.titleRow}>
              <Badge label={e.severity} tone={severityTone(e.severity === 'normal' ? 'info' : e.severity)} />
              <Text style={textStyles.strong}>{titleCase(e.category)}</Text>
              <View style={{ flex: 1 }} />
              <Text style={textStyles.mono}>{e.ended_at ? formatDateTime(e.started_at) : 'ongoing'}</Text>
            </View>
            <Text style={textStyles.muted}>{titleCase(e.status)}</Text>
            {e.reasons.slice(0, 2).map((r) => (
              <Text key={r} style={textStyles.body}>
                • {r}
              </Text>
            ))}
            {e.contributions.length ? (
              <Text style={textStyles.mono}>
                Main signals: {e.contributions.slice(0, 3).map((c) => `${c.sensor} ${formatPercent(c.share)}`).join(', ')}
              </Text>
            ) : null}
          </Card>
        ))
      ) : anomalies.data ? (
        <Text style={textStyles.muted}>No anomaly episodes in the last 7 days.</Text>
      ) : anomalies.error ? (
        <Text style={textStyles.muted}>Anomalies unavailable: {anomalies.error}</Text>
      ) : null}

      <SectionTitle>Maintenance and incident history</SectionTitle>
      {timeline.data?.items.length ? (
        <Card>
          {timeline.data.items.map((t, i) => (
            <TimelineRow key={`${t.entity_id}-${t.at}-${i}`} item={t} />
          ))}
        </Card>
      ) : timeline.data ? (
        <EmptyView title="No history yet" body="Alerts, incidents and work orders for this machine appear here." />
      ) : timeline.error ? (
        <Text style={textStyles.muted}>History unavailable: {timeline.error}</Text>
      ) : null}

      <Button
        label="Ask Copilot about this machine"
        variant="secondary"
        onPress={() =>
          router.push({
            pathname: '/copilot',
            params: { machine_id: m.id, label: `${m.machine_id} ${m.name}` },
          })
        }
      />
    </ScrollView>
  );
}

function ScrollViewChips({ children }: { children: React.ReactNode }) {
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: Spacing.two }}>
      {children}
    </ScrollView>
  );
}

function TimelineRow({ item }: { item: TimelineItem }) {
  const open = () => {
    if (item.entity_type === 'alert') router.push(`/alerts/${item.entity_id}`);
    else if (item.entity_type === 'incident') router.push(`/incidents/${item.entity_id}`);
    else router.push(`/work-orders/${item.entity_id}`);
  };
  return (
    <Text style={styles.timeline} onPress={open} accessibilityRole="link">
      <Text style={textStyles.mono}>{formatDateTime(item.at)}  </Text>
      <Text style={textStyles.body}>{item.title}</Text>
      {item.status ? <Text style={textStyles.muted}> · {titleCase(item.status)}</Text> : null}
    </Text>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: Colors.background },
  content: { padding: Spacing.three, gap: Spacing.three, paddingBottom: Spacing.five },
  titleRow: { flexDirection: 'row', alignItems: 'center', gap: Spacing.two },
  reasons: { borderColor: 'rgba(245, 196, 81, 0.35)' },
  reasonText: { color: Colors.warning, fontSize: 13 },
  metrics: { flexDirection: 'row', flexWrap: 'wrap', gap: Spacing.two },
  metric: {
    flexGrow: 1,
    flexBasis: '30%',
    padding: Spacing.two,
    backgroundColor: Colors.surface,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: Colors.border,
    gap: 2,
  },
  metricValue: { color: Colors.text, fontSize: 16, fontWeight: '600' },
  big: { color: Colors.text, fontSize: 32, fontWeight: '700' },
  warn: { color: Colors.warning, fontSize: 13 },
  timeline: { paddingVertical: 6, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: Colors.border },
});
