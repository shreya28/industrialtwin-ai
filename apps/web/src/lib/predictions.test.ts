import { describe, expect, it } from "vitest";

import type { Prediction } from "@/lib/api";
import { applyEvent } from "@/lib/telemetry";
import { byRisk, forecastRows, formatRul, mergePredictions } from "@/lib/predictions";

const prediction = (over: Partial<Prediction> = {}): Prediction => ({
  id: "p1",
  machine_id: "m1",
  machine_tag: "PMP-1",
  created_at: "2026-11-29T10:00:00Z",
  window_end: "2026-11-29T10:00:00Z",
  model_version: "v1",
  degradation: 0.1,
  failure_risk: 0.05,
  failure_risk_level: "low",
  rul_hours: null,
  rul_capped: false,
  confidence: "high",
  data_completeness: 1,
  temperature_forecast: [],
  vibration_forecast: [],
  ...over,
});

describe("formatRul", () => {
  it("never claims more precision than the model has", () => {
    expect(formatRul(prediction())).toBe("Not estimated");
    expect(formatRul(prediction({ rul_hours: 72, rul_capped: true }))).toBe("> 72 h");
    expect(formatRul(prediction({ rul_hours: 0.4 }))).toBe("< 1 h");
    expect(formatRul(prediction({ rul_hours: 17.6 }))).toBe("~18 h");
  });
});

describe("mergePredictions", () => {
  it("keeps the newest prediction per machine", () => {
    const old = prediction({ created_at: "2026-11-29T10:00:00Z", failure_risk: 0.1 });
    const newer = prediction({ id: "p2", created_at: "2026-11-29T10:01:00Z", failure_risk: 0.2 });
    const merged = mergePredictions({}, [newer, old]);
    expect(merged.m1.id).toBe("p2");
    expect(mergePredictions(merged, [old])).toBe(merged); // unchanged -> same object
  });
});

describe("byRisk", () => {
  it("orders by level, then score, then degradation; missing last", () => {
    const high = prediction({ failure_risk_level: "high", failure_risk: 0.6 });
    const elevated = prediction({ failure_risk_level: "elevated", failure_risk: 0.9 });
    const low = prediction({ degradation: 0.4 });
    const lowest = prediction({ degradation: 0.1 });
    const sorted = [lowest, undefined, elevated, low, high].sort(byRisk);
    expect(sorted).toEqual([high, elevated, low, lowest, undefined]);
  });
});

describe("forecastRows", () => {
  it("joins the forecast to the last actual point", () => {
    const rows = forecastRows(
      [
        { t: 0, value: 50 },
        { t: 60_000, value: null },
        { t: 120_000, value: 52 },
      ],
      [{ horizon_min: 15, at: new Date(1_020_000).toISOString(), value: 55, low: 53, high: 58 }],
    );
    expect(rows).toEqual([
      { t: 0, actual: 50 },
      { t: 120_000, actual: 52, predicted: 52, band: [52, 52] },
      { t: 1_020_000, predicted: 55, band: [53, 58] },
    ]);
  });

  it("without a forecast is just the actual series", () => {
    expect(forecastRows([{ t: 0, value: 1 }], [])).toEqual([{ t: 0, actual: 1 }]);
  });
});

describe("applyEvent", () => {
  it("ignores prediction events (they do not change machine state)", () => {
    const machines: never[] = [];
    expect(applyEvent(machines, { type: "predictions", items: [prediction()] })).toBe(machines);
  });
});
