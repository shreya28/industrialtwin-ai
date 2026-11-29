/** Pure helpers for live telemetry state (unit-tested in telemetry.test.ts). */

import type {
  Limit,
  MachineState,
  MachineSummary,
  MetricKey,
  Metrics,
  ReadingPoint,
} from "@/lib/api";
import type { LiveEvent } from "@/lib/live";

export type SeriesPoint = { t: number } & Metrics;

export const METRIC_META: Record<MetricKey, { label: string; unit: string; digits: number }> = {
  temperature_c: { label: "Temperature", unit: "°C", digits: 1 },
  vibration_mm_s: { label: "Vibration", unit: "mm/s", digits: 2 },
  pressure_bar: { label: "Pressure", unit: "bar", digits: 2 },
  current_a: { label: "Current", unit: "A", digits: 1 },
  power_kw: { label: "Power", unit: "kW", digits: 1 },
  rpm: { label: "Speed", unit: "rpm", digits: 0 },
  utilization_pct: { label: "Utilization", unit: "%", digits: 0 },
};

export function formatMetric(key: MetricKey, value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  const { digits, unit } = METRIC_META[key];
  // Very small pressures (fans, ~0.03 bar) need more precision to be meaningful.
  const d = key === "pressure_bar" && Math.abs(value) < 0.1 ? 3 : digits;
  return `${value.toFixed(d)} ${unit}`;
}

export const toPoint = (time: string, metrics: Metrics): SeriesPoint => ({
  t: Date.parse(time),
  ...metrics,
});

export const fromReading = (r: ReadingPoint): SeriesPoint => toPoint(r.time, r);

/**
 * Merge new points into a series: sorted by time, one point per timestamp (newest copy
 * wins), only the last `cap` points kept.
 */
export function mergeSeries(existing: SeriesPoint[], incoming: SeriesPoint[], cap: number) {
  if (incoming.length === 0) return existing;
  const byTime = new Map<number, SeriesPoint>();
  for (const p of existing) byTime.set(p.t, p);
  for (const p of incoming) byTime.set(p.t, p);
  const merged = [...byTime.values()].sort((a, b) => a.t - b.t);
  return merged.length > cap ? merged.slice(merged.length - cap) : merged;
}

/** Apply a live event to the machine list. Returns the same array if nothing changed. */
export function applyEvent(machines: MachineSummary[], event: LiveEvent): MachineSummary[] {
  if (event.type === "readings") {
    const newest = new Map<string, (typeof event.items)[number]>();
    for (const item of event.items) {
      const prev = newest.get(item.id);
      if (!prev || Date.parse(item.time) >= Date.parse(prev.time)) newest.set(item.id, item);
    }
    if (newest.size === 0) return machines;
    return machines.map((m) => {
      const item = newest.get(m.id);
      if (!item) return m;
      if (m.latest && Date.parse(m.latest.time) > Date.parse(item.time)) return m; // stale
      return {
        ...m,
        state: item.state,
        reasons: item.reasons,
        state_since: m.state === item.state ? m.state_since : item.time,
        last_reading_at: item.time,
        latest: { time: item.time, metrics: item.metrics, sim_health: item.sim_health ?? null },
      };
    });
  }
  if (event.type === "state") {
    return machines.map((m) =>
      m.id === event.id
        ? { ...m, state: event.state, reasons: event.reasons, state_since: event.since }
        : m,
    );
  }
  return machines;
}

export type Filters = { machineType: string; state: string };

export function filterMachines(machines: MachineSummary[], f: Filters): MachineSummary[] {
  return machines.filter(
    (m) =>
      (f.machineType === "all" || m.machine_type === f.machineType) &&
      (f.state === "all" || m.state === f.state),
  );
}

/** Severity order for sorting and summarising (offline sorts last: it means "no data"). */
export const STATE_ORDER: Record<MachineState, number> = {
  critical: 0,
  warning: 1,
  degraded: 2,
  normal: 3,
  offline: 4,
};

/** Limit lines worth drawing on a chart (non-null thresholds), alarm before warning. */
export function limitLines(limit: Limit | undefined) {
  if (!limit) return [];
  const lines: { value: number; kind: "warning" | "alarm"; side: "high" | "low" }[] = [];
  if (limit.alarm_high !== null) lines.push({ value: limit.alarm_high, kind: "alarm", side: "high" });
  if (limit.warn_high !== null) lines.push({ value: limit.warn_high, kind: "warning", side: "high" });
  if (limit.warn_low !== null) lines.push({ value: limit.warn_low, kind: "warning", side: "low" });
  if (limit.alarm_low !== null) lines.push({ value: limit.alarm_low, kind: "alarm", side: "low" });
  return lines;
}
