/** Work orders: assigned to me, pending, overdue, completed — or one machine's maintenance history. */
import { router, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';

import { ChipRow, ListScreen } from '@/components/list-screen';
import { WorkOrderRow } from '@/components/rows';
import { SitePicker } from '@/components/site-picker';
import { Chip } from '@/components/ui';
import { useMe } from '@/lib/auth';
import { useLiveEvent } from '@/lib/live';
import type { Query } from '@/lib/api';
import { useSite } from '@/lib/site';
import type { Page, WorkOrderSummary } from '@/lib/types';
import { useResource } from '@/lib/use-resource';

const VIEWS = [
  { key: 'mine', label: 'Assigned to me' },
  { key: 'open', label: 'All open' },
  { key: 'pending', label: 'Pending' },
  { key: 'overdue', label: 'Overdue' },
  { key: 'completed', label: 'Completed' },
] as const;
type View = (typeof VIEWS)[number]['key'];

export default function MaintenanceScreen() {
  const params = useLocalSearchParams<{ filter?: string; machine_id?: string; machine?: string }>();
  const me = useMe();
  const { siteId } = useSite();
  const [view, setView] = useState<View>(VIEWS.some((v) => v.key === params.filter) ? (params.filter as View) : 'mine');
  const machineId = params.machine_id ?? null;
  const [limit, setLimit] = useState(50);

  let query: Query;
  if (machineId) {
    query = { machine_id: machineId, sort: 'created_at' };
  } else {
    query = { site_id: siteId };
    if (view === 'mine') Object.assign(query, { assignee_id: me.user.id, open: true, sort: 'due_at', order: 'asc' });
    if (view === 'open') Object.assign(query, { open: true, sort: 'due_at', order: 'asc' });
    if (view === 'pending') Object.assign(query, { status: ['pending', 'scheduled'], sort: 'due_at', order: 'asc' });
    if (view === 'overdue') Object.assign(query, { overdue: true, sort: 'due_at', order: 'asc' });
    if (view === 'completed') Object.assign(query, { status: ['completed'], sort: 'created_at' });
  }
  const res = useResource<Page<WorkOrderSummary>>('/work-orders', { query: { ...query, limit }, cache: true });
  useLiveEvent('notifications', () => void res.reload());

  return (
    <ListScreen
      res={res}
      noun="work orders"
      keyOf={(w) => w.id}
      renderItem={(w) => <WorkOrderRow w={w} />}
      emptyTitle={machineId ? 'No maintenance recorded for this machine' : view === 'mine' ? 'Nothing assigned to you' : 'No work orders here'}
      onLoadMore={() => setLimit((n) => Math.min(n + 50, 100))}
      loadingMore={res.refreshing}
      header={
        machineId ? (
          <ChipRow>
            <Chip label={`History: ${params.machine ?? 'machine'}`} selected onPress={() => {}} />
            <Chip label="Show all work orders" selected={false} onPress={() => router.setParams({ machine_id: undefined, machine: undefined })} />
          </ChipRow>
        ) : (
          <>
            <SitePicker />
            <ChipRow>
              {VIEWS.map((v) => (
                <Chip key={v.key} label={v.label} selected={view === v.key} onPress={() => setView(v.key)} />
              ))}
            </ChipRow>
          </>
        )
      }
    />
  );
}
