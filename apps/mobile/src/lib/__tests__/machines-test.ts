import { applyReadings, applyState, filterMachines, sortMachines } from '@/lib/machines';
import type { MachineSummary } from '@/lib/types';

function machine(id: string, tag: string, state: MachineSummary['state'], temp: number, time = '2026-12-03T10:00:00Z'): MachineSummary {
  return {
    id,
    machine_id: tag,
    name: `Machine ${tag}`,
    factory_id: 'PLT-A',
    machine_type: tag.startsWith('P') ? 'pump' : 'compressor',
    state,
    reasons: [],
    latest: { time, metrics: { temperature_c: temp, vibration_mm_s: temp / 10 }, sim_health: null },
  } as unknown as MachineSummary;
}

const items = [machine('a', 'P-2', 'normal', 50), machine('b', 'C-1', 'critical', 80), machine('c', 'P-1', 'warning', 95)];

test('filter by search, state and type', () => {
  expect(filterMachines(items, { search: 'p-', state: null, type: null }).map((m) => m.id)).toEqual(['a', 'c']);
  expect(filterMachines(items, { search: '', state: 'critical', type: null }).map((m) => m.id)).toEqual(['b']);
  expect(filterMachines(items, { search: '', state: null, type: 'pump' })).toHaveLength(2);
});

test('sort orders', () => {
  expect(sortMachines(items, 'attention').map((m) => m.id)).toEqual(['b', 'c', 'a']);
  expect(sortMachines(items, 'tag').map((m) => m.machine_id)).toEqual(['C-1', 'P-1', 'P-2']);
  expect(sortMachines(items, 'temperature').map((m) => m.id)).toEqual(['c', 'b', 'a']);
});

test('live readings update in place and never go back in time', () => {
  const next = applyReadings(items, [
    { id: 'a', time: '2026-12-03T10:05:00Z', metrics: { temperature_c: 61 }, state: 'warning', reasons: ['hot'] },
    { id: 'b', time: '2026-12-03T09:00:00Z', metrics: { temperature_c: 10 }, state: 'normal', reasons: [] },
    { id: 'zzz', time: '2026-12-03T10:05:00Z', metrics: {}, state: 'normal', reasons: [] },
  ]);
  expect(next[0].state).toBe('warning');
  expect(next[0].latest?.metrics.temperature_c).toBe(61);
  expect(next[1]).toBe(items[1]);
  expect(applyReadings(items, [])).toBe(items);
});

test('state events', () => {
  const next = applyState(items, { id: 'c', state: 'offline' });
  expect(next[2].state).toBe('offline');
  expect(applyState(items, { id: 'nope', state: 'offline' })).toBe(items);
});
