import { describe, expect, it } from "vitest";

import type { Limit, MachineSummary, Metrics } from "@/lib/api";
import { RISK_COLOR } from "@/lib/predictions";
import { STATE_COLOR } from "@/lib/status";
import {
  layoutMachines,
  limitRatio,
  machineTint,
  NEUTRAL_BODY,
  NO_DATA_BODY,
  rampColor,
  SEQUENTIAL_RAMP,
  shakeAmplitude,
  spinRate,
  valueAtRatio,
  WARN_POSITION,
  ZONES,
} from "@/lib/twin";

// The ten machines of services/simulator/fleet.json (ids are what the backend returns).
const FLEET = [
  ["PMP-101", "pump"],
  ["PMP-102", "pump"],
  ["MTR-201", "motor"],
  ["MTR-202", "motor"],
  ["CMP-301", "compressor"],
  ["CMP-302", "compressor"],
  ["FAN-401", "fan"],
  ["FAN-402", "fan"],
  ["GBX-501", "gearbox"],
  ["GBX-502", "gearbox"],
] as const;

const machines = FLEET.map(([machine_id, machine_type]) => ({
  id: `uuid-${machine_id}`,
  machine_id,
  machine_type,
}));

const TEMP: Limit = { warn_low: null, alarm_low: null, warn_high: 71.5, alarm_high: 81.5 };

const metrics = (over: Partial<Metrics> = {}): Metrics => ({
  temperature_c: 55,
  vibration_mm_s: 1.2,
  pressure_bar: 4,
  current_a: 20,
  power_kw: 10,
  rpm: 2900,
  utilization_pct: 70,
  ...over,
});

const machine = (over: Partial<MachineSummary> = {}) =>
  ({
    state: "normal",
    latest: { time: "2026-01-01T00:00:00Z", metrics: metrics() },
    ...over,
  }) as Pick<MachineSummary, "state" | "latest">;

describe("layoutMachines", () => {
  const layout = layoutMachines(machines);

  it("places every machine, keyed by its backend id", () => {
    expect(layout.size).toBe(10);
    for (const m of machines) expect(layout.has(m.id)).toBe(true);
  });

  it("puts each machine in its type's zone, two per zone", () => {
    for (const m of machines) {
      expect(layout.get(m.id)?.zone).toBe(ZONES[m.machine_type]);
    }
    const perZone = new Map<string, number>();
    for (const p of layout.values()) perZone.set(p.zone.id, (perZone.get(p.zone.id) ?? 0) + 1);
    expect([...perZone.values()]).toEqual([2, 2, 2, 2, 2]);
  });

  it("gives every machine a distinct position at least 3 m from any other", () => {
    const pts = [...layout.values()].map((p) => p.position);
    for (let i = 0; i < pts.length; i++)
      for (let j = i + 1; j < pts.length; j++) {
        const d = Math.hypot(pts[i][0] - pts[j][0], pts[i][2] - pts[j][2]);
        expect(d).toBeGreaterThanOrEqual(3);
      }
  });

  it("is deterministic regardless of input order", () => {
    const shuffled = layoutMachines([...machines].reverse());
    for (const m of machines) expect(shuffled.get(m.id)?.position).toEqual(layout.get(m.id)?.position);
  });

  it("sends unknown machine types to the unassigned bay", () => {
    const l = layoutMachines([
      ...machines,
      { id: "uuid-X", machine_id: "X-1", machine_type: "conveyor" as never },
    ]);
    expect(l.get("uuid-X")?.zone).toBe(ZONES.unassigned);
  });
});

describe("limit-relative colour scale", () => {
  it("puts the warning limit at 2/3 and the alarm limit at 1", () => {
    expect(limitRatio(71.5, TEMP)).toBeCloseTo(WARN_POSITION);
    expect(limitRatio(81.5, TEMP)).toBe(1);
    expect(limitRatio(51.5, TEMP)).toBe(0);
    expect(limitRatio(120, TEMP)).toBe(1); // clamped
    expect(limitRatio(10, TEMP)).toBe(0);
  });

  it("is null without data or usable limits", () => {
    expect(limitRatio(null, TEMP)).toBeNull();
    expect(limitRatio(60, undefined)).toBeNull();
    expect(limitRatio(60, { ...TEMP, alarm_high: null })).toBeNull();
  });

  it("inverts for legend ticks", () => {
    expect(valueAtRatio(WARN_POSITION, TEMP)).toBeCloseTo(71.5);
    expect(valueAtRatio(1, TEMP)).toBeCloseTo(81.5);
  });

  it("ramps from the darkest to the lightest step", () => {
    expect(rampColor(0)).toBe(SEQUENTIAL_RAMP[0]);
    expect(rampColor(1)).toBe(SEQUENTIAL_RAMP[SEQUENTIAL_RAMP.length - 1]);
    expect(rampColor(0.5)).toMatch(/^#[0-9a-f]{6}$/);
  });
});

describe("machineTint", () => {
  const limits = { temperature_c: TEMP };

  it("is neutral in the normal view", () => {
    expect(machineTint("normal", machine(), limits)).toBe(NEUTRAL_BODY);
    expect(machineTint("normal", machine({ state: "offline" }), limits)).toBe(NO_DATA_BODY);
  });

  it("uses the status palette in the health view", () => {
    for (const s of ["normal", "degraded", "warning", "critical", "offline"] as const)
      expect(machineTint("health", machine({ state: s }), limits)).toBe(STATE_COLOR[s]);
  });

  it("maps temperature through the machine's own limits", () => {
    const hot = machineTint(
      "temperature",
      machine({ latest: { time: "t", metrics: metrics({ temperature_c: 81.5 }) } }),
      limits,
    );
    expect(hot).toBe(SEQUENTIAL_RAMP[SEQUENTIAL_RAMP.length - 1]);
  });

  it("shows no-data for offline machines, missing values or missing limits", () => {
    expect(machineTint("temperature", machine({ state: "offline" }), limits)).toBe(NO_DATA_BODY);
    expect(
      machineTint(
        "temperature",
        machine({ latest: { time: "t", metrics: metrics({ temperature_c: null }) } }),
        limits,
      ),
    ).toBe(NO_DATA_BODY);
    expect(machineTint("vibration", machine(), limits)).toBe(NO_DATA_BODY);
  });
});

describe("motion", () => {
  it("keeps relative shaft speeds", () => {
    expect(spinRate(3000) / spinRate(60)).toBeCloseTo(50);
    expect(spinRate(null)).toBe(0);
    expect(spinRate(10_000)).toBe(12); // capped
  });

  it("shakes noticeably only near or over the limit", () => {
    expect(shakeAmplitude(0.3)).toBeLessThan(0.005);
    expect(shakeAmplitude(1)).toBeGreaterThan(0.01);
    expect(shakeAmplitude(null)).toBe(0);
  });
});

describe("homeView", () => {
  it("keeps the default view on wide canvases and pulls back on narrow ones", async () => {
    const { homeView, HOME_VIEW } = await import("@/lib/twin");
    expect(homeView(16 / 9).position).toEqual([...HOME_VIEW.position]);
    const narrow = homeView(0.6).position;
    const dist = (p: number[]) => Math.hypot(p[0], p[1] - 0, p[2] - 0.5);
    expect(dist(narrow)).toBeGreaterThan(dist([...HOME_VIEW.position]) * 2);
  });
});

describe("machineTint in failure-risk mode", () => {
  it("colours by predicted risk; no prediction or offline shows no colour", () => {
    const limits = {};
    expect(machineTint("risk", machine(), limits, "high")).toBe(RISK_COLOR.high);
    expect(machineTint("risk", machine(), limits, "low")).toBe(RISK_COLOR.low);
    expect(machineTint("risk", machine(), limits)).toBe(NO_DATA_BODY);
    expect(machineTint("risk", machine({ state: "offline" }), limits, "high")).toBe(NO_DATA_BODY);
  });
});
