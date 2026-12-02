import type {
  Candidate,
  Controller,
  Delta,
  EpisodeStep,
  MachineParameters,
  OperatingPoint,
  SeriesRow,
} from "@/lib/api";

/**
 * Chart colours. Validated with the dataviz palette checker on the dark card surface
 * (#111b30). Current vs modified reuse the repo's measured/forecast pair (blue solid,
 * magenta dashed, so never colour alone); the three controllers use categorical slots
 * 1–3 (blue, orange, aqua; all-pairs CVD ΔE ≥ 12.8), each also with its own dash pattern.
 */
export const BASELINE_COLOR = "#3987e5";
export const MODIFIED_COLOR = "#d55181";
export const CONTROLLER_COLOR: Record<Controller, string> = {
  rl: "#338ced",
  demand_following: "#e76624",
  nominal: "#00a888",
};
export const CONTROLLER_DASH: Record<Controller, string | undefined> = {
  rl: undefined,
  demand_following: "6 3",
  nominal: "2 3",
};
export const CONTROLLER_LABEL: Record<Controller, string> = {
  rl: "RL agent (PPO)",
  demand_following: "Demand-following (conventional)",
  nominal: "Nominal (no optimisation)",
};

export const SERIES_METRICS = [
  { key: "temperature_c", label: "Temperature", unit: "°C" },
  { key: "vibration_mm_s", label: "Vibration", unit: "mm/s" },
  { key: "pressure_bar", label: "Pressure", unit: "bar" },
  { key: "rpm", label: "Speed", unit: "rpm" },
  { key: "power_kw", label: "Power", unit: "kW" },
] as const satisfies readonly { key: keyof SeriesRow; label: string; unit: string }[];

export type SeriesKey = (typeof SERIES_METRICS)[number]["key"];

/** Baseline and modified runs as one row per minute, for a two-line chart. */
export function pairSeries(
  baseline: SeriesRow[],
  modified: SeriesRow[],
  key: SeriesKey,
): { minute: number; baseline?: number; modified?: number }[] {
  const byMinute = new Map<number, { minute: number; baseline?: number; modified?: number }>();
  for (const r of baseline) byMinute.set(r.minute, { minute: r.minute, baseline: r[key] });
  for (const r of modified) {
    const row = byMinute.get(r.minute) ?? { minute: r.minute };
    row.modified = r[key];
    byMinute.set(r.minute, row);
  }
  return [...byMinute.values()].sort((a, b) => a.minute - b.minute);
}

/** Signed change with unit, e.g. "−3.2 kW (−12.5 %)". */
export function formatDelta(d: Pick<Delta, "change" | "change_pct">, unit = "", digits = 2) {
  if (d.change === null) return "—";
  const sign = d.change > 0 ? "+" : d.change < 0 ? "−" : "±";
  const abs = Number(Math.abs(d.change).toFixed(digits));
  const pct =
    d.change_pct === null || d.change_pct === undefined
      ? ""
      : ` (${d.change_pct > 0 ? "+" : d.change_pct < 0 ? "−" : "±"}${Math.abs(d.change_pct).toFixed(1)} %)`;
  return `${sign}${abs}${unit ? ` ${unit}` : ""}${pct}`;
}

/**
 * Whether a change is an improvement. ``lowerIsBetter`` metrics (energy, stress, risk,
 * temperature, vibration) improve when they fall. Changes under ``tolerancePct`` are
 * "neutral" so noise is not presented as a gain.
 */
export function changeTone(
  d: Pick<Delta, "change" | "change_pct">,
  lowerIsBetter: boolean,
  tolerancePct = 0.5,
): "better" | "worse" | "neutral" {
  if (d.change === null || d.change === 0) return "neutral";
  if (d.change_pct !== null && d.change_pct !== undefined && Math.abs(d.change_pct) < tolerancePct)
    return "neutral";
  const fell = d.change < 0;
  return fell === lowerIsBetter ? "better" : "worse";
}

/** Speed the drive runs at when none is set (the VFD's load-following curve). */
export function curveSpeed(loadPct: number): number {
  return Math.round((55 + 0.45 * loadPct) * 100) / 100;
}

/** Starting values for the what-if controls: the machine's current operating point. */
export function defaultPoint(p: MachineParameters): OperatingPoint {
  const load = p.context.current.load_pct;
  return {
    load_pct: load,
    speed_pct: p.controls.speed_pct ? curveSpeed(load) : null,
    ambient_c: null,
  };
}

export function sameRequestPoint(a: OperatingPoint, b: OperatingPoint): boolean {
  return a.load_pct === b.load_pct && a.speed_pct === b.speed_pct && a.ambient_c === b.ambient_c;
}

/** ``vfd``: false for fixed-speed machines (no speed to describe). */
export function describePoint(p: OperatingPoint, vfd = true): string {
  const parts = [`load ${p.load_pct.toFixed(0)} %`];
  if (p.speed_pct !== null) parts.push(`speed ${p.speed_pct.toFixed(0)} %`);
  else if (vfd) parts.push("speed on drive curve");
  if (p.ambient_c !== null) parts.push(`ambient ${p.ambient_c} °C`);
  return parts.join(", ");
}

export type ParetoPoint = {
  x: number;
  y: number;
  kind: "pareto" | "current" | "chosen";
  c: Candidate;
};

function samePoint(a: Candidate, b: Candidate | null): boolean {
  return !!b && a.point.load_pct === b.point.load_pct && a.point.speed_pct === b.point.speed_pct;
}

/** Points for the Pareto chart (energy vs health stress): every Pareto candidate, the
 * current point and the chosen one (each drawn once). */
export function paretoPoints(
  pareto: Candidate[],
  baseline: Candidate,
  best: Candidate | null,
): ParetoPoint[] {
  const at = (c: Candidate, kind: ParetoPoint["kind"]): ParetoPoint => ({
    x: c.objectives.energy_kw,
    y: c.objectives.health_stress,
    kind,
    c,
  });
  const out = pareto
    .filter((c) => !samePoint(c, best) && !samePoint(c, baseline))
    .map((c) => at(c, "pareto"));
  out.push(at(baseline, "current"));
  if (best && !samePoint(best, baseline)) out.push(at(best, "chosen"));
  return out;
}

/** Episode traces of several controllers as one row per control interval. */
export function episodeRows(
  traces: Partial<Record<Controller, EpisodeStep[]>>,
  key: "output" | "power_kw" | "load_pct",
): Record<string, number>[] {
  const rows = new Map<number, Record<string, number>>();
  for (const [name, trace] of Object.entries(traces) as [Controller, EpisodeStep[]][]) {
    for (const s of trace) {
      const row = rows.get(s.minute) ?? { minute: s.minute, demand: s.demand * 100 };
      row[name] = key === "output" ? s.output * 100 : s[key];
      rows.set(s.minute, row);
    }
  }
  return [...rows.values()].sort((a, b) => a.minute - b.minute);
}
