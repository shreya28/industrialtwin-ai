import { describe, expect, it } from "vitest";

import type { AnomalyAssessment, MachineSummary } from "@/lib/api";
import {
  byAttention,
  CATEGORY_LABEL,
  contributionText,
  mergeAssessments,
  STATUS_META,
} from "@/lib/anomalies";
import { applyEvent } from "@/lib/telemetry";
import { machineTint, NO_DATA_BODY } from "@/lib/twin";

const assessment = (
  over: Partial<AnomalyAssessment> = {},
): AnomalyAssessment => ({
  machine_id: "m1",
  machine_tag: "PMP-1",
  assessed_at: "2026-11-29T10:00:00Z",
  model_version: "v",
  window_end: "2026-11-29T10:00:00Z",
  severity: "normal",
  status: "known_operating",
  category: "none",
  alert: false,
  reasons: [],
  votes: { warning: 0, critical: 0 },
  scores: {},
  contributions: [],
  residuals: {},
  guard: null,
  novelty: null,
  data_completeness: 1,
  ...over,
});

describe("byAttention", () => {
  it("puts investigation alerts first, then severity, then status; missing last", () => {
    const alert = assessment({
      alert: true,
      status: "unseen_pattern",
      severity: "warning",
    });
    const critical = assessment({
      severity: "critical",
      status: "known_fault",
    });
    const uncertain = assessment({ status: "uncertain" });
    const normal = assessment();
    const sorted = [normal, undefined, uncertain, critical, alert].sort(
      byAttention,
    );
    expect(sorted).toEqual([alert, critical, uncertain, normal, undefined]);
  });
});

describe("mergeAssessments", () => {
  it("keeps the newest assessment per machine", () => {
    const old = assessment({
      assessed_at: "2026-11-29T10:00:00Z",
      severity: "warning",
    });
    const newer = assessment({ assessed_at: "2026-11-29T10:01:00Z" });
    const merged = mergeAssessments({}, [newer, old]);
    expect(merged.m1.severity).toBe("normal");
    expect(mergeAssessments(merged, [old])).toBe(merged);
  });
});

describe("labels", () => {
  it("names the top contributors as shares", () => {
    expect(
      contributionText([
        { sensor: "vibration_mm_s", share: 0.51 },
        { sensor: "temperature_c", share: 0.19 },
        { sensor: "pressure_bar", share: 0.1 },
      ]),
    ).toBe("Vibration 51% · Temperature 19%");
  });
  it("covers every category the API can return", () => {
    for (const c of [
      "vibration",
      "thermal",
      "pressure",
      "power",
      "mechanical_electrical",
      "data_quality",
      "rapid_transient",
    ]) {
      expect(CATEGORY_LABEL[c]).toBeTruthy();
    }
  });
});

describe("twin anomalies view", () => {
  const machine = (state: MachineSummary["state"]) => ({ state, latest: null });
  it("colours by status; unassessed or offline shows no colour", () => {
    expect(
      machineTint("anomalies", machine("normal"), {}, null, "unseen_pattern"),
    ).toBe(STATUS_META.unseen_pattern.color);
    expect(machineTint("anomalies", machine("normal"), {}, null)).toBe(
      NO_DATA_BODY,
    );
    expect(
      machineTint("anomalies", machine("offline"), {}, null, "known_fault"),
    ).toBe(NO_DATA_BODY);
  });
  it("live anomaly events do not change machine state", () => {
    const machines: never[] = [];
    expect(
      applyEvent(machines, { type: "anomalies", items: [assessment()] }),
    ).toBe(machines);
  });
});
