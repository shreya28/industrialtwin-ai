/** Alert centre and incidents, with filters. Both lists reload when the live feed reports changes. */
import { useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { ChipRow, ListScreen } from '@/components/list-screen';
import { AlertRow, IncidentRow } from '@/components/rows';
import { SitePicker } from '@/components/site-picker';
import { Chip } from '@/components/ui';
import { Spacing } from '@/constants/theme';
import type { Query } from '@/lib/api';
import { useMe } from '@/lib/auth';
import { useLiveEvent } from '@/lib/live';
import { useSite } from '@/lib/site';
import type { Alert, AlertSeverity, IncidentSummary, Page } from '@/lib/types';
import { useResource } from '@/lib/use-resource';

type Segment = 'alerts' | 'incidents';
const SEVERITIES: AlertSeverity[] = ['critical', 'high', 'warning', 'info'];
type AlertView = 'active' | 'open' | 'acknowledged' | 'resolved';
const ALERT_VIEWS: { key: AlertView; label: string; query: Query }[] = [
  { key: 'active', label: 'Active', query: { status: ['active'] } },
  { key: 'open', label: 'Unresolved', query: { active: true } },
  { key: 'acknowledged', label: 'Acknowledged', query: { status: ['acknowledged'] } },
  { key: 'resolved', label: 'Resolved', query: { status: ['resolved'] } },
];
type IncidentView = 'open' | 'mine' | 'done';

export default function AlertsScreen() {
  const params = useLocalSearchParams<{ tab?: string; view?: string; severity?: string }>();
  const [segment, setSegment] = useState<Segment>(params.tab === 'incidents' ? 'incidents' : 'alerts');
  return (
    <View style={styles.flex}>
      <View style={styles.segment}>
        <Chip label="Alerts" selected={segment === 'alerts'} onPress={() => setSegment('alerts')} />
        <Chip label="Incidents" selected={segment === 'incidents'} onPress={() => setSegment('incidents')} />
      </View>
      {segment === 'alerts' ? (
        <AlertList
          initialView={ALERT_VIEWS.some((v) => v.key === params.view) ? (params.view as AlertView) : 'open'}
          initialSeverity={SEVERITIES.includes(params.severity as AlertSeverity) ? (params.severity as AlertSeverity) : null}
        />
      ) : (
        <IncidentList initialView={params.view === 'mine' || params.view === 'done' ? params.view : 'open'} />
      )}
    </View>
  );
}

// The API caps a page at 100 rows; "Load more" grows the page up to that.
const PAGE = 50;

function AlertList({ initialView, initialSeverity }: { initialView: AlertView; initialSeverity: AlertSeverity | null }) {
  const { siteId } = useSite();
  const [view, setView] = useState<AlertView>(initialView);
  const [severity, setSeverity] = useState<AlertSeverity | null>(initialSeverity);
  const [limit, setLimit] = useState(PAGE);
  const viewQuery = ALERT_VIEWS.find((v) => v.key === view)!.query;
  const res = useResource<Page<Alert>>('/alerts', {
    query: { site_id: siteId, severity: severity ? [severity] : undefined, limit, sort: 'last_seen_at', ...viewQuery },
    cache: true,
  });
  useLiveEvent('alerts', () => void res.reload());
  return (
    <ListScreen
      res={res}
      noun="alerts"
      keyOf={(a) => a.id}
      renderItem={(a) => <AlertRow a={a} />}
      emptyTitle="No alerts here"
      emptyBody="Nothing matches these filters."
      onLoadMore={() => setLimit((n) => Math.min(n + PAGE, 100))}
      loadingMore={res.refreshing}
      header={
        <>
          <SitePicker />
          <ChipRow>
            {ALERT_VIEWS.map((v) => (
              <Chip key={v.key} label={v.label} selected={view === v.key} onPress={() => setView(v.key)} />
            ))}
          </ChipRow>
          <ChipRow>
            <Chip label="All severities" selected={severity === null} onPress={() => setSeverity(null)} />
            {SEVERITIES.map((s) => (
              <Chip key={s} label={s} selected={severity === s} onPress={() => setSeverity(severity === s ? null : s)} />
            ))}
          </ChipRow>
        </>
      }
    />
  );
}

function IncidentList({ initialView }: { initialView: IncidentView }) {
  const me = useMe();
  const { siteId } = useSite();
  const [view, setView] = useState<IncidentView>(initialView);
  const [limit, setLimit] = useState(PAGE);
  const query =
    view === 'open'
      ? { open: true }
      : view === 'mine'
        ? { open: true, assignee_id: me.user.id }
        : { open: false };
  const res = useResource<Page<IncidentSummary>>('/incidents', {
    query: { site_id: siteId, limit, sort: 'opened_at', ...query },
    cache: true,
  });
  useLiveEvent('notifications', () => void res.reload());
  return (
    <ListScreen
      res={res}
      noun="incidents"
      keyOf={(i) => i.id}
      renderItem={(i) => <IncidentRow i={i} />}
      emptyTitle={view === 'mine' ? 'No incidents assigned to you' : 'No incidents here'}
      onLoadMore={() => setLimit((n) => Math.min(n + PAGE, 100))}
      loadingMore={res.refreshing}
      header={
        <>
          <SitePicker />
          <ChipRow>
            <Chip label="Open" selected={view === 'open'} onPress={() => setView('open')} />
            <Chip label="Assigned to me" selected={view === 'mine'} onPress={() => setView('mine')} />
            <Chip label="Resolved / closed" selected={view === 'done'} onPress={() => setView('done')} />
          </ChipRow>
        </>
      }
    />
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  segment: { flexDirection: 'row', gap: Spacing.two, paddingHorizontal: Spacing.three, paddingTop: Spacing.three },
});
