import { describe, expect, it } from "vitest";

import type { MachineSummary, Metrics } from "@/lib/api";
import { liveUrl, reconnectDelayMs } from "@/lib/live";
import {
  applyEvent,
  filterMachines,
  formatMetric,
  limitLines,
  mergeSeries,
  type SeriesPoint,
} from "@/lib/telemetry";

const metrics = (over: Partial<Metrics> = {}): Metrics => ({
  temperature_c: 50,
  vibration_mm_s: 1,
  pressure_bar: 4,
  current_a: 20,
  power_kw: 10,
  rpm: 2900,
  utilization_pct: 70,
  ...over,
});

const point = (t: number, temperature_c = 50): SeriesPoint => ({ t, ...metrics({ temperature_c }) });

const machine = (id: string, over: Partial<MachineSummary> = {}): MachineSummary => ({
  id,
  machine_id: id.toUpperCase(),
  factory_id: "PLANT-A",
  name: `Machine ${id}`,
  machine_type: "pump",
  lifecycle_status: "operational",
  state: "normal",
  reasons: [],
  state_since: null,
  last_reading_at: "2026-01-01T00:00:00Z",
  latest: { time: "2026-01-01T00:00:00Z", metrics: metrics() },
  ...over,
});

describe("mergeSeries", () => {
  it("sorts, de-duplicates by timestamp and caps from the oldest end", () => {
    const merged = mergeSeries([point(1), point(3)], [point(2), point(3, 99), point(4)], 3);
    expect(merged.map((p) => p.t)).toEqual([2, 3, 4]);
    expect(merged.find((p) => p.t === 3)?.temperature_c).toBe(99); // newest copy wins
  });

  it("returns the same array when there is nothing new", () => {
    const existing = [point(1)];
    expect(mergeSeries(existing, [], 10)).toBe(existing);
  });
});

describe("applyEvent", () => {
  const base = [machine("a"), machine("b")];

  it("updates latest values and state from a readings event", () => {
    const next = applyEvent(base, {
      type: "readings",
      items: [
        {
          id: "a",
          machine_id: "A",
          factory_id: "PLANT-A",
          time: "2026-01-01T00:00:05Z",
          metrics: metrics({ temperature_c: 88 }),
          state: "critical",
          reasons: ["temperature_c 88 ≥ alarm 80"],
        },
      ],
    });
    expect(next[0].state).toBe("critical");
    expect(next[0].latest?.metrics.temperature_c).toBe(88);
    expect(next[0].state_since).toBe("2026-01-01T00:00:05Z");
    expect(next[1]).toBe(base[1]); // untouched machines keep identity
  });

  it("ignores readings older than what is shown", () => {
    const next = applyEvent(base, {
      type: "readings",
      items: [
        {
          id: "a",
          machine_id: "A",
          factory_id: "PLANT-A",
          time: "2025-12-31T23:59:00Z",
          metrics: metrics({ temperature_c: 1 }),
          state: "warning",
          reasons: [],
        },
      ],
    });
    expect(next[0]).toBe(base[0]);
  });

  it("applies offline state events", () => {
    const next = applyEvent(base, {
      type: "state",
      id: "b",
      machine_id: "B",
      state: "offline",
      reasons: ["no telemetry for 10s"],
      since: "2026-01-01T00:01:00Z",
    });
    expect(next[1].state).toBe("offline");
  });

  it("leaves the list alone for other events", () => {
    expect(applyEvent(base, { type: "heartbeat", time: "x" })).toBe(base);
  });
});

describe("filters and formatting", () => {
  it("filters by type and state", () => {
    const list = [machine("a"), machine("b", { machine_type: "fan", state: "warning" })];
    expect(filterMachines(list, { machineType: "fan", state: "all" }).map((m) => m.id)).toEqual([
      "b",
    ]);
    expect(filterMachines(list, { machineType: "all", state: "normal" }).map((m) => m.id)).toEqual([
      "a",
    ]);
  });

  it("formats metrics with units and placeholders", () => {
    expect(formatMetric("temperature_c", 61.234)).toBe("61.2 °C");
    expect(formatMetric("pressure_bar", 0.0312)).toBe("0.031 bar");
    expect(formatMetric("rpm", null)).toBe("—");
  });

  it("lists only configured limit lines", () => {
    expect(
      limitLines({ warn_low: null, alarm_low: null, warn_high: 70, alarm_high: 80 }).map(
        (l) => l.kind,
      ),
    ).toEqual(["alarm", "warning"]);
    expect(limitLines(undefined)).toEqual([]);
  });
});

describe("live connection helpers", () => {
  it("derives the WebSocket URL from the API URL", () => {
    expect(liveUrl("http://localhost:8000")).toBe("ws://localhost:8000/api/v1/ws/live");
    expect(liveUrl("https://api.example.com")).toBe("wss://api.example.com/api/v1/ws/live");
  });

  it("backs off exponentially with a cap", () => {
    expect(reconnectDelayMs(0, () => 0.5)).toBe(500);
    expect(reconnectDelayMs(3, () => 0.5)).toBe(4000);
    expect(reconnectDelayMs(20, () => 0.5)).toBe(15000);
  });
});
