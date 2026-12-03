/** Pure helpers for the machine list (unit-tested). */
import type { MachineState, MachineSummary, Metrics } from '@/lib/types';

export type MachineSort = 'attention' | 'tag' | 'temperature' | 'vibration';

const RANK: Record<MachineState, number> = { critical: 0, warning: 1, offline: 2, degraded: 3, normal: 4 };

export function filterMachines(
  items: MachineSummary[],
  { search, state, type }: { search: string; state: MachineState | null; type: string | null },
): MachineSummary[] {
  const q = search.trim().toLowerCase();
  return items.filter(
    (m) =>
      (!state || m.state === state) &&
      (!type || m.machine_type === type) &&
      (!q || m.machine_id.toLowerCase().includes(q) || m.name.toLowerCase().includes(q) || m.factory_id.toLowerCase().includes(q)),
  );
}

export function sortMachines(items: MachineSummary[], sort: MachineSort): MachineSummary[] {
  const metric = (m: MachineSummary, k: keyof Metrics) => m.latest?.metrics[k] ?? -Infinity;
  const copy = [...items];
  switch (sort) {
    case 'attention':
      return copy.sort((a, b) => RANK[a.state] - RANK[b.state] || a.machine_id.localeCompare(b.machine_id));
    case 'tag':
      return copy.sort((a, b) => a.machine_id.localeCompare(b.machine_id));
    case 'temperature':
      return copy.sort((a, b) => metric(b, 'temperature_c') - metric(a, 'temperature_c'));
    case 'vibration':
      return copy.sort((a, b) => metric(b, 'vibration_mm_s') - metric(a, 'vibration_mm_s'));
  }
}

export type LiveReading = {
  id: string;
  time: string;
  metrics: Metrics;
  sim_health?: number | null;
  state: MachineState;
  reasons: string[];
};

/** Apply a batch of live readings to the list; unknown machines are ignored. */
export function applyReadings(items: MachineSummary[], readings: LiveReading[]): MachineSummary[] {
  if (!readings.length) return items;
  const byId = new Map(readings.map((r) => [r.id, r]));
  let changed = false;
  const next = items.map((m) => {
    const r = byId.get(m.id);
    if (!r || (m.latest && Date.parse(r.time) < Date.parse(m.latest.time))) return m;
    changed = true;
    return {
      ...m,
      state: r.state,
      reasons: r.reasons,
      last_reading_at: r.time,
      latest: { time: r.time, metrics: r.metrics, sim_health: r.sim_health ?? null },
    };
  });
  return changed ? next : items;
}

/** Apply a state change (mainly "offline") from the live feed. */
export function applyState(
  items: MachineSummary[],
  event: { id: string; state: MachineState; reasons?: string[]; since?: string },
): MachineSummary[] {
  let changed = false;
  const next = items.map((m) => {
    if (m.id !== event.id) return m;
    changed = true;
    return { ...m, state: event.state, reasons: event.reasons ?? m.reasons, state_since: event.since ?? m.state_since };
  });
  return changed ? next : items;
}
