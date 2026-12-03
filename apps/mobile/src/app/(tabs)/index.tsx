import { router } from 'expo-router';
import { useCallback, useMemo } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { LineChart, type Point } from '@/components/line-chart';
import { MachineRow } from '@/components/rows';
import { SitePicker } from '@/components/site-picker';
import { Stat, StatGrid } from '@/components/stat';
import { StatusBanner } from '@/components/status-banner';
import { Card, EmptyView, ErrorView, LoadingView, SectionTitle, textStyles } from '@/components/ui';
import { Colors, Spacing } from '@/constants/theme';
import { useMe } from '@/lib/auth';
import { timeAgo } from '@/lib/format';
import { useLiveEvent } from '@/lib/live';
import { useSite } from '@/lib/site';
import type { DashboardOverview, MachineSummary, OperationsReport, OperationsSummary, Page } from '@/lib/types';
import { useResource } from '@/lib/use-resource';

const ATTENTION: Record<string, number> = { critical: 0, warning: 1, offline: 2, degraded: 3, normal: 4 };

export default function DashboardScreen() {
  const me = useMe();
  const { siteId, site } = useSite();
  const query = { site_id: siteId };
  const ops = useResource<OperationsSummary>('/operations/summary', { query, cache: true });
  const fleet = useResource<DashboardOverview>('/dashboard/overview', { query, cache: true });
  const machines = useResource<Page<MachineSummary>>('/machines', { query: { ...query, limit: 100 }, cache: true });
  const trend = useResource<OperationsReport>('/analytics/operations', {
    query: { site_id: siteId, granularity: 'day', limit: 1 },
    cache: true,
  });

  const refreshing = ops.refreshing || fleet.refreshing || machines.refreshing || trend.refreshing;
  const refresh = useCallback(() => {
    void Promise.all([ops.reload(), fleet.reload(), machines.reload(), trend.reload()]);
  }, [ops, fleet, machines, trend]);

  // New or escalated alerts and machine state changes arrive over the live feed.
  useLiveEvent('alerts', () => void ops.reload());
  useLiveEvent('state', () => void Promise.all([fleet.reload(), machines.reload()]));

  const attention = useMemo(
    () =>
      (machines.data?.items ?? [])
        .filter((m) => m.state !== 'normal')
        .sort((a, b) => (ATTENTION[a.state] ?? 9) - (ATTENTION[b.state] ?? 9))
        .slice(0, 5),
    [machines.data],
  );

  const availability: Point[] = (trend.data?.series ?? []).map((p) => ({ t: Date.parse(p.start), v: p.availability_pct }));
  const health: Point[] = (trend.data?.series ?? []).map((p) => ({ t: Date.parse(p.start), v: p.avg_health_pct }));
  const oldest = Math.min(...[ops, fleet, machines].map((r) => r.fetchedAt ?? Infinity));
  const anyStale = ops.stale || fleet.stale || machines.stale;

  const firstLoad = ops.loading && !ops.data && fleet.loading && !fleet.data;
  const failed = !ops.data && !fleet.data && (ops.error || fleet.error);

  return (
    <ScrollView
        style={styles.screen}
        contentContainerStyle={styles.content}
        contentInsetAdjustmentBehavior="automatic"
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} tintColor={Colors.accent} />}>
        <View style={styles.header}>
          <View style={{ flex: 1 }}>
            <Text style={textStyles.muted}>{me.organization.name}</Text>
            <Text style={textStyles.title} accessibilityRole="header">
              {site ? `${site.code} · ${site.name}` : 'All sites'}
            </Text>
          </View>
        </View>
        <SitePicker />
        <StatusBanner stale={anyStale} fetchedAt={Number.isFinite(oldest) ? oldest : null} />

        {firstLoad ? <LoadingView /> : null}
        {failed ? <ErrorView message={ops.error ?? fleet.error ?? ''} onRetry={refresh} /> : null}

        {fleet.data ? (
          <>
            <SectionTitle right={<Text style={textStyles.mono}>{fleet.data.total_machines} machines</Text>}>
              Machine health
            </SectionTitle>
            <StatGrid>
              <Stat label="Operational" value={String(fleet.data.operational_machines)} tone={Colors.success} onPress={() => router.push({ pathname: '/machines', params: { state: 'normal' } })} />
              <Stat label="Warning" value={String(fleet.data.warning_machines)} tone={Colors.warning} onPress={() => router.push({ pathname: '/machines', params: { state: 'warning' } })} />
              <Stat label="Critical" value={String(fleet.data.critical_machines)} tone={Colors.danger} onPress={() => router.push({ pathname: '/machines', params: { state: 'critical' } })} />
              <Stat label="Offline" value={String(fleet.data.states.offline ?? 0)} tone={Colors.textSecondary} onPress={() => router.push({ pathname: '/machines', params: { state: 'offline' } })} />
            </StatGrid>
          </>
        ) : null}

        {ops.data ? (
          <>
            <SectionTitle right={ops.data.simulated ? <Text style={textStyles.mono}>simulated data</Text> : undefined}>
              Operations
            </SectionTitle>
            <StatGrid>
              <Stat
                label="Active alerts"
                value={String(ops.data.active_alerts_total)}
                tone={(ops.data.active_alerts.critical ?? 0) > 0 ? Colors.danger : Colors.text}
                hint={`${ops.data.active_alerts.critical ?? 0} critical · ${ops.data.unacknowledged_alerts} unacknowledged`}
                onPress={() => router.push('/alerts')}
              />
              <Stat
                label="Open incidents"
                value={String(ops.data.open_incidents_total)}
                tone={ops.data.unresolved_critical > 0 ? Colors.danger : Colors.text}
                hint={`${ops.data.unresolved_critical} critical`}
                onPress={() => router.push({ pathname: '/alerts', params: { tab: 'incidents' } })}
              />
              <Stat
                label="Pending maintenance"
                value={String((ops.data.work_orders.pending ?? 0) + (ops.data.work_orders.scheduled ?? 0) + (ops.data.work_orders.in_progress ?? 0))}
                hint={`${ops.data.work_orders.in_progress ?? 0} in progress`}
                onPress={() => router.push('/maintenance')}
              />
              <Stat
                label="Overdue work orders"
                value={String(ops.data.overdue_work_orders)}
                tone={ops.data.overdue_work_orders > 0 ? Colors.danger : Colors.text}
                onPress={() => router.push({ pathname: '/maintenance', params: { filter: 'overdue' } })}
              />
            </StatGrid>
          </>
        ) : null}

        {trend.data && trend.data.series.length ? (
          <>
            <SectionTitle right={<Text style={textStyles.mono}>last 7 days</Text>}>Trends</SectionTitle>
            <Card>
              <LineChart points={availability} label="Availability" unit="%" digits={0} color={Colors.success} />
            </Card>
            <Card>
              <LineChart points={health} label="Average health" unit="%" digits={0} color={Colors.accent} />
            </Card>
          </>
        ) : trend.error && !trend.data ? (
          <Text style={textStyles.muted}>Trends unavailable: {trend.error}</Text>
        ) : null}

        <SectionTitle right={machines.fetchedAt ? <Text style={textStyles.mono}>{timeAgo(new Date(machines.fetchedAt).toISOString())}</Text> : undefined}>
          Needs attention
        </SectionTitle>
        {machines.data && attention.length === 0 ? (
          <EmptyView title="All machines normal" body="No machine is in a warning, critical or offline state." />
        ) : null}
        {attention.map((m) => (
          <MachineRow key={m.id} m={m} />
        ))}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: Colors.background },
  content: { padding: Spacing.three, gap: Spacing.three, paddingBottom: Spacing.five },
  header: { flexDirection: 'row', alignItems: 'center', gap: Spacing.two },
});
