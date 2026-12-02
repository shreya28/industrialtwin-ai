import { describe, expect, it } from "vitest";

import type { Candidate, SeriesRow } from "@/lib/api";
import {
  changeTone,
  curveSpeed,
  describePoint,
  episodeRows,
  formatDelta,
  pairSeries,
  paretoPoints,
} from "@/lib/simulation";

const row = (minute: number, power_kw: number): SeriesRow => ({
  minute,
  temperature_c: 50,
  vibration_mm_s: 1,
  pressure_bar: 4,
  rpm: 2900,
  power_kw,
  current_a: 20,
  health: 1,
  output_frac: 0.7,
});

const cand = (load: number, speed: number | null, energy: number, stress: number): Candidate => ({
  point: { load_pct: load, speed_pct: speed, ambient_c: null },
  objectives: { energy_kw: energy, health_stress: stress, energy_per_output: 1, downtime_risk: 0 },
  output_pct: 70,
  feasible: true,
  violations: [],
  risk_source: "alarm-limit proximity",
  pareto: true,
  score: null,
});

describe("simulation helpers", () => {
  it("pairs baseline and modified series by minute", () => {
    const rows = pairSeries([row(0, 10), row(1, 11)], [row(1, 8), row(0, 9)], "power_kw");
    expect(rows).toEqual([
      { minute: 0, baseline: 10, modified: 9 },
      { minute: 1, baseline: 11, modified: 8 },
    ]);
  });

  it("formats signed deltas with a real minus sign", () => {
    expect(formatDelta({ change: -3.214, change_pct: -12.54 }, "kW")).toBe("−3.21 kW (−12.5 %)");
    expect(formatDelta({ change: 2, change_pct: null }, "°C")).toBe("+2 °C");
    expect(formatDelta({ change: null, change_pct: null })).toBe("—");
  });

  it("calls tiny changes neutral and respects the metric direction", () => {
    expect(changeTone({ change: -1, change_pct: -10 }, true)).toBe("better");
    expect(changeTone({ change: -1, change_pct: -10 }, false)).toBe("worse");
    expect(changeTone({ change: 0.01, change_pct: 0.1 }, true)).toBe("neutral");
  });

  it("follows the drive's speed curve", () => {
    expect(curveSpeed(100)).toBe(100);
    expect(curveSpeed(0)).toBe(55);
  });

  it("describes operating points", () => {
    expect(describePoint({ load_pct: 70, speed_pct: null, ambient_c: null })).toBe(
      "load 70 %, speed on drive curve",
    );
    expect(describePoint({ load_pct: 70, speed_pct: 80, ambient_c: 35 })).toBe(
      "load 70 %, speed 80 %, ambient 35 °C",
    );
  });

  it("draws current and chosen points once each", () => {
    const base = cand(55, null, 20, 1);
    const best = cand(80, 55, 15, 0.8);
    const pts = paretoPoints([best, cand(60, 60, 17, 0.9)], base, best);
    expect(pts.map((p) => p.kind).sort()).toEqual(["chosen", "current", "pareto"]);
    // No change recommended: the chosen point is the current one, drawn as "current".
    expect(paretoPoints([base], base, base).map((p) => p.kind)).toEqual(["current"]);
  });

  it("merges controller traces into percent-of-rated rows", () => {
    const step = (minute: number, output: number) => ({
      minute,
      demand: 0.6,
      output,
      load_pct: 60,
      speed_pct: null,
      power_kw: 10,
      max_temperature_c: 50,
      max_vibration_mm_s: 1,
    });
    const rows = episodeRows({ rl: [step(5, 0.61)], nominal: [step(5, 0.7)] }, "output");
    expect(rows).toHaveLength(1);
    expect(rows[0].demand).toBeCloseTo(60);
    expect(rows[0].rl).toBeCloseTo(61);
    expect(rows[0].nominal).toBeCloseTo(70);
  });
});
