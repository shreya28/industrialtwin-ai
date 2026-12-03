import { describe, expect, it } from "vitest";

import {
  MAX_SERIES,
  OTHER_COLOR,
  SERIES_COLORS,
  filterParams,
  nextStatuses,
  periodLabel,
  presetWindow,
  siteColors,
  stackBySite,
  type EnergyReport,
  type EnergySite,
} from "@/lib/analytics";

const site = (code: string, kwh: number, series: number[]): EnergySite => ({
  id: code,
  code,
  name: code,
  machines: 1,
  share_pct: null,
  series_kwh: series,
  energy_kwh: kwh,
  avg_power_kw: null,
  peak_power_kw: null,
  coverage_pct: null,
  data_source: "real",
});

const report = (sites: EnergySite[], periods = 2): EnergyReport => ({
  scope: {
    start: "2026-01-01T00:00:00Z",
    end: "2026-01-03T00:00:00Z",
    granularity: "day",
    timezone: "UTC",
    sites: [],
    machines: sites.length,
    data_through: "2026-01-03T00:00:00Z",
    notes: [],
  },
  totals: { energy_kwh: 0, avg_power_kw: null, peak_power_kw: null, coverage_pct: null, data_source: "real" },
  series: Array.from({ length: periods }, (_, i) => ({
    start: `2026-01-0${i + 1}T00:00:00Z`,
    end: `2026-01-0${i + 2}T00:00:00Z`,
    energy_kwh: sites.reduce((s, x) => s + x.series_kwh[i], 0),
    avg_power_kw: null,
    peak_power_kw: null,
    coverage_pct: null,
  })),
  by_site: sites,
  by_machine: [],
  hourly_profile: [],
  peak_hours: [],
  assumptions: [],
});

describe("presetWindow", () => {
  const now = new Date("2026-03-10T12:00:00Z");
  it("ends now and spans the preset", () => {
    expect(presetWindow("7d", now)).toEqual({
      start: "2026-03-03T12:00:00.000Z",
      end: "2026-03-10T12:00:00.000Z",
    });
  });
  it("passes custom inputs through as ISO", () => {
    const w = presetWindow("custom", now, { start: "2026-03-01T00:00Z", end: "" });
    expect(w.start).toBe("2026-03-01T00:00:00.000Z");
    expect(w.end).toBeUndefined();
  });
});

describe("filterParams", () => {
  it("drops empty filters", () => {
    expect(filterParams({ start: "s", site_id: "", machine_type: "pump" })).toEqual({
      start: "s",
      end: undefined,
      site_id: undefined,
      machine_type: "pump",
      machine_id: undefined,
      granularity: undefined,
    });
  });
});

describe("siteColors", () => {
  it("follows the site code, not the order sites arrive in", () => {
    const a = siteColors(["B", "A"]);
    const b = siteColors(["A", "B", "A"]);
    expect(a.get("A")).toBe(SERIES_COLORS[0]);
    expect(a.get("B")).toBe(b.get("B"));
  });
  it("never generates a colour past the palette", () => {
    const codes = Array.from({ length: 10 }, (_, i) => `S${i}`);
    const colors = siteColors(codes);
    expect(colors.get("S9")).toBe(OTHER_COLOR);
    expect(new Set([...colors.values()]).size).toBe(MAX_SERIES + 1);
  });
});

describe("stackBySite", () => {
  it("keeps every site when they fit", () => {
    const { rows, keys } = stackBySite(report([site("B", 3, [1, 2]), site("A", 5, [2, 3])]));
    expect(keys).toEqual(["A", "B"]);
    expect(rows[1]).toMatchObject({ A: 3, B: 2, total: 5 });
  });
  it("folds the smallest sites into Other and preserves totals", () => {
    const sites = Array.from({ length: 9 }, (_, i) => site(`S${i}`, 10 - i, [10 - i, 1]));
    const { rows, keys } = stackBySite(report(sites));
    expect(keys).toHaveLength(MAX_SERIES);
    expect(keys.at(-1)).toBe("Other");
    const first = rows[0];
    const sum = keys.reduce((s, k) => s + Number(first[k] ?? 0), 0);
    expect(sum).toBeCloseTo(first.total, 5);
  });
});

describe("periodLabel", () => {
  it("formats in the report time zone", () => {
    // 18:30 UTC is midnight of the next day in India.
    expect(periodLabel("2026-01-01T18:30:00Z", "day", "Asia/Kolkata")).toBe(
      periodLabel("2026-01-02T00:00:00Z", "day", "UTC"),
    );
    expect(periodLabel("2026-01-01T18:30:00Z", "day", "UTC")).toBe(
      periodLabel("2026-01-01T00:00:00Z", "day", "UTC"),
    );
  });
  it("survives an unknown zone", () => {
    expect(periodLabel("2026-01-01T00:00:00Z", "month", "Not/AZone")).toBeTruthy();
  });
});

describe("nextStatuses", () => {
  it("mirrors the API transitions", () => {
    expect(nextStatuses("new")).toEqual(["accepted", "rejected"]);
    expect(nextStatuses("accepted")).toEqual(["completed", "rejected"]);
    expect(nextStatuses("completed")).toEqual([]);
    expect(nextStatuses("rejected")).toEqual([]);
  });
});
