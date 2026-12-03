// Milestone 9: analytics. Types mirror services/api/app/schemas/analytics.py.

import { config } from "@/lib/config";
import { ApiError, request, type Page } from "@/lib/api";
import { query } from "@/lib/operations";

export type DataSource = "simulated" | "real" | "mixed" | "none";
export type Granularity = "hour" | "day" | "week" | "month";
export type Level = "low" | "medium" | "high";
export type InsightSeverity = "info" | "warning" | "high" | "critical";

export type SiteBrief = { id: string; code: string; name: string };

export type ScopeOut = {
  start: string;
  end: string;
  granularity: Granularity;
  timezone: string;
  sites: SiteBrief[];
  machines: number;
  data_through: string;
  notes: string[];
};

export type MachineRef = {
  machine_id: string;
  tag: string;
  name: string;
  machine_type: string;
  site_id: string;
  site_code: string;
};

export type EnergyFigures = {
  energy_kwh: number;
  avg_power_kw: number | null;
  peak_power_kw: number | null;
  coverage_pct: number | null;
  data_source: DataSource;
};

export type EnergyPeriod = {
  start: string;
  end: string;
  energy_kwh: number;
  avg_power_kw: number | null;
  peak_power_kw: number | null;
  coverage_pct: number | null;
};

export type EnergySite = SiteBrief &
  EnergyFigures & { machines: number; share_pct: number | null; series_kwh: number[] };

export type EnergyMachine = MachineRef &
  EnergyFigures & {
    share_pct: number | null;
    kwh_per_running_hour: number | null;
    load_pct: number | null;
    running_hours: number;
    rated_power_kw: number | null;
    avg_power_pct_of_rated: number | null;
  };

export type EnergyReport = {
  scope: ScopeOut;
  totals: EnergyFigures;
  series: EnergyPeriod[];
  by_site: EnergySite[];
  by_machine: EnergyMachine[];
  hourly_profile: { hour: number; avg_power_kw: number | null; energy_kwh: number }[];
  peak_hours: { start: string; energy_kwh: number }[];
  assumptions: string[];
};

export type OpsFigures = {
  observed_hours: number;
  uptime_hours: number;
  downtime_hours: number;
  running_hours: number;
  idle_hours: number;
  availability_pct: number | null;
  utilization_pct: number | null;
  load_pct: number | null;
  degraded_hours: number;
  abnormal_hours: number;
  avg_health_pct: number | null;
  data_source: DataSource;
};

export type Reliability = {
  incidents_opened: number;
  failures: number;
  critical_alerts: number;
  mtbf_hours: number | null;
  mtbf_note: string | null;
  mttr_hours: number | null;
  mttr_note: string | null;
  work_orders_created: number;
  work_orders_completed: number;
  open_work_orders: number;
  overdue_work_orders: number;
  mean_repair_hours: number | null;
};

export type HealthTrend = {
  predictions: number;
  degradation_start: number | null;
  degradation_end: number | null;
  degradation_change: number | null;
  slope_per_day: number | null;
  r2: number | null;
  latest_failure_risk: number | null;
  latest_failure_risk_level: string | null;
  latest_rul_hours: number | null;
};

export type OpsMachine = MachineRef & {
  figures: OpsFigures;
  reliability: Reliability;
  health: HealthTrend;
};

export type OpsPeriod = {
  start: string;
  end: string;
  availability_pct: number | null;
  utilization_pct: number | null;
  downtime_hours: number;
  abnormal_hours: number;
  avg_health_pct: number | null;
  avg_degradation: number | null;
  failures: number;
  work_orders_completed: number;
};

export type OperationsReport = {
  scope: ScopeOut;
  totals: OpsFigures;
  reliability: Reliability;
  series: OpsPeriod[];
  by_site: (SiteBrief & { machines: number; figures: OpsFigures; reliability: Reliability })[];
  by_machine: OpsMachine[];
  machines_total: number;
  limit: number;
  offset: number;
  assumptions: string[];
};

export type Insight = MachineRef & {
  key: string;
  kind: string;
  severity: InsightSeverity;
  title: string;
  explanation: string;
  evidence: Record<string, unknown>;
  confidence: Level;
  simulated: boolean;
  baseline_start: string | null;
  baseline_end: string | null;
  related_alerts: { id: string; rule: string; severity: string; title: string; status: string }[];
  related_anomalies: { id: string; started_at: string; severity: string; category: string }[];
  already_alerted: boolean;
};

export type InsightsReport = {
  scope: ScopeOut;
  baseline_days: number;
  insights: Insight[];
  checked: Record<string, number>;
  skipped: { machine_id: string; tag: string; rule: string; reason: string }[];
};

export const RECOMMENDATION_STATUSES = ["new", "accepted", "rejected", "completed"] as const;
export type RecommendationStatus = (typeof RECOMMENDATION_STATUSES)[number];

export type LinkRef = { id: string; number: number; title: string; status: string };

export type Recommendation = MachineRef & {
  id: string;
  number: number;
  kind: string;
  title: string;
  rationale: string;
  action: string;
  severity: InsightSeverity;
  impact: Level;
  impact_detail: string;
  confidence: Level;
  priority: number;
  evidence: Record<string, unknown>;
  simulated: boolean;
  status: RecommendationStatus;
  status_note: string | null;
  decided_by: string | null;
  decided_at: string | null;
  completed_at: string | null;
  incident: LinkRef | null;
  work_order: LinkRef | null;
  first_detected_at: string;
  last_detected_at: string;
};

export type Objectives = {
  energy_kw: number | null;
  health_stress: number | null;
  energy_per_output: number | null;
  downtime_risk: number | null;
};

export type OptimizationMachine = MachineRef & {
  status: "ok" | "infeasible" | "error";
  detail: string | null;
  demand_pct: number | null;
  baseline_point: Record<string, number> | null;
  optimized_point: Record<string, number> | null;
  baseline: Objectives | null;
  optimized: Objectives | null;
  change_pct: Record<keyof Objectives, number | null>;
  recommend_change: boolean;
  weighted_gain_pct: number | null;
  risk_source: string | null;
  measured_avg_power_kw: number | null;
  measured_coverage_pct: number | null;
};

export type Weights = { energy: number; health: number; efficiency: number; risk: number };

export type OptimizationReport = {
  simulated: true;
  physical_control: "disabled";
  note: string;
  weights: Weights;
  constraints: string[];
  assumptions: string[];
  machines: OptimizationMachine[];
  simulated_totals: Record<string, number | null>;
  measured_totals: Record<string, number | null>;
};

export type AnalyticsReport = {
  generated_at: string;
  scope: ScopeOut;
  energy: EnergyReport;
  operations: OperationsReport;
  insights: InsightsReport;
  recommendations: Recommendation[];
  recommendations_total: number;
};

export type AnalyticsStatus = {
  rollup_minutes: number;
  data_through: string | null;
  last_run_at: string | null;
  machines_with_data: number;
};

// --- filters -----------------------------------------------------------------------------------

export const RANGE_PRESETS = [
  { id: "24h", label: "Last 24 hours", hours: 24 },
  { id: "7d", label: "Last 7 days", hours: 24 * 7 },
  { id: "30d", label: "Last 30 days", hours: 24 * 30 },
  { id: "90d", label: "Last 90 days", hours: 24 * 90 },
  { id: "365d", label: "Last 12 months", hours: 24 * 365 },
  { id: "custom", label: "Custom", hours: 0 },
] as const;
export type RangePreset = (typeof RANGE_PRESETS)[number]["id"];

export type Filters = {
  start?: string;
  end?: string;
  site_id?: string;
  machine_type?: string;
  machine_id?: string;
  granularity?: Granularity;
};

/** The ISO window for a preset (or the custom inputs), ending at ``now``. */
export function presetWindow(
  preset: RangePreset,
  now: Date,
  custom?: { start?: string; end?: string },
): { start?: string; end?: string } {
  if (preset === "custom") {
    const toIso = (v?: string) => (v ? new Date(v).toISOString() : undefined);
    return { start: toIso(custom?.start), end: toIso(custom?.end) };
  }
  const hours = RANGE_PRESETS.find((r) => r.id === preset)?.hours ?? 24 * 7;
  return {
    start: new Date(now.getTime() - hours * 3_600_000).toISOString(),
    end: now.toISOString(),
  };
}

export function filterParams(f: Filters): Record<string, string | undefined> {
  return {
    start: f.start,
    end: f.end,
    site_id: f.site_id || undefined,
    machine_type: f.machine_type || undefined,
    machine_id: f.machine_id || undefined,
    granularity: f.granularity || undefined,
  };
}

// --- colour and chart helpers ------------------------------------------------------------------

/** Categorical order validated on the dark card surface (#111b30) with the dataviz checker:
 * fixed slots, never cycled. Sites beyond the seventh fold into "Other". */
export const SERIES_COLORS = [
  "#338ced",
  "#e76624",
  "#00a888",
  "#d28e05",
  "#e24d8b",
  "#0aac23",
  "#9887ef",
] as const;
export const OTHER_COLOR = "#7f8aa3";
export const MAX_SERIES = SERIES_COLORS.length;

/** Colour per site, assigned by site code (so it follows the site, never its rank). */
export function siteColors(codes: string[]): Map<string, string> {
  const sorted = [...new Set(codes)].sort();
  const out = new Map<string, string>();
  sorted.forEach((code, i) => out.set(code, i < MAX_SERIES ? SERIES_COLORS[i] : OTHER_COLOR));
  return out;
}

export type StackRow = { start: string; end: string; total: number } & Record<string, number | string>;

/** Energy per period, one key per site (top sites by energy keep their own key; the rest
 * are summed into "Other" so the chart never needs a generated colour). */
export function stackBySite(rep: EnergyReport): { rows: StackRow[]; keys: string[] } {
  const ranked = [...rep.by_site].sort((a, b) => b.energy_kwh - a.energy_kwh);
  const own = ranked.slice(0, ranked.length > MAX_SERIES ? MAX_SERIES - 1 : MAX_SERIES);
  const rest = ranked.slice(own.length);
  const keys = [...own.map((s) => s.code).sort(), ...(rest.length ? ["Other"] : [])];
  const rows = rep.series.map((p, i) => {
    const row: StackRow = { start: p.start, end: p.end, total: p.energy_kwh };
    for (const s of own) row[s.code] = s.series_kwh[i] ?? 0;
    if (rest.length) {
      row.Other = round(rest.reduce((sum, s) => sum + (s.series_kwh[i] ?? 0), 0), 2);
    }
    return row;
  });
  return { rows, keys };
}

export function round(v: number, digits = 1): number {
  const f = 10 ** digits;
  return Math.round(v * f) / f;
}

export const fmtNum = (v: number | null | undefined, digits = 1, unit = ""): string =>
  v === null || v === undefined ? "—" : `${v.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })}${unit}`;

/** Period label in the report's time zone. */
export function periodLabel(iso: string, granularity: Granularity, timeZone: string): string {
  const d = new Date(iso);
  const opts: Intl.DateTimeFormatOptions =
    granularity === "hour"
      ? { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }
      : granularity === "month"
        ? { year: "numeric", month: "short" }
        : { month: "short", day: "numeric" };
  try {
    return new Intl.DateTimeFormat(undefined, { ...opts, timeZone }).format(d);
  } catch {
    return new Intl.DateTimeFormat(undefined, opts).format(d);
  }
}

export const KIND_LABEL: Record<string, string> = {
  energy_above_baseline: "Energy above baseline",
  availability_drop: "Availability drop",
  abnormal_state_increase: "More time outside limits",
  health_worsening: "Worsening health",
  recurring_anomalies: "Recurring anomalies",
};

export const SOURCE_LABEL: Record<DataSource, string> = {
  real: "Live",
  simulated: "Simulated",
  mixed: "Partly simulated",
  none: "No telemetry",
};

/** Next status choices for a recommendation (mirrors the API's transitions). */
export function nextStatuses(status: RecommendationStatus): RecommendationStatus[] {
  if (status === "new") return ["accepted", "rejected"];
  if (status === "accepted") return ["completed", "rejected"];
  return [];
}

// --- API -----------------------------------------------------------------------------------------

const V1 = "/api/v1/analytics";
const get = <T>(path: string, signal?: AbortSignal) => request<T>(`${V1}${path}`, { signal });
const post = <T>(path: string, body?: unknown) =>
  request<T>(`${V1}${path}`, {
    method: "POST",
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const analyticsApi = {
  status: (signal?: AbortSignal) => get<AnalyticsStatus>("/status", signal),
  machines: (f: Filters, signal?: AbortSignal) =>
    get<MachineRef[]>(`/machines${query(filterParams({ ...f, machine_id: undefined }))}`, signal),
  energy: (f: Filters, signal?: AbortSignal) =>
    get<EnergyReport>(`/energy${query(filterParams(f))}`, signal),
  operations: (f: Filters, page: { limit: number; offset: number }, signal?: AbortSignal) =>
    get<OperationsReport>(
      `/operations${query({ ...filterParams(f), limit: String(page.limit), offset: String(page.offset) })}`,
      signal,
    ),
  insights: (f: Filters, signal?: AbortSignal) =>
    get<InsightsReport>(`/insights${query(filterParams(f))}`, signal),
  report: (f: Filters, signal?: AbortSignal) =>
    get<AnalyticsReport>(`/report${query(filterParams(f))}`, signal),
  recommendations: (
    params: { status?: RecommendationStatus[]; site_id?: string; machine_id?: string; limit: number; offset: number },
    signal?: AbortSignal,
  ) =>
    get<Page<Recommendation>>(
      `/recommendations${query({
        status: params.status,
        site_id: params.site_id,
        machine_id: params.machine_id,
        limit: String(params.limit),
        offset: String(params.offset),
      })}`,
      signal,
    ),
  generate: (siteId?: string) =>
    post<{ created: number; updated: number; completed: number; insights: number }>(
      `/recommendations/generate${query({ site_id: siteId })}`,
    ),
  setStatus: (
    id: string,
    body: { status: RecommendationStatus; note?: string; create_work_order?: boolean },
  ) => post<Recommendation>(`/recommendations/${encodeURIComponent(id)}/status`, body),
  optimize: (body: {
    site_id?: string;
    machine_ids: string[];
    weights: Weights;
    start?: string;
    end?: string;
  }) => post<OptimizationReport>("/optimization", body),
};

export type CsvKind = "energy" | "operations" | "recommendations" | "report";

/** Downloads a CSV export with the session cookie (a plain link would not send it
 * cross-port). The file name comes from the API. */
export async function downloadCsv(kind: CsvKind, params: Record<string, string | string[] | undefined>) {
  const res = await fetch(`${config.apiBaseUrl}${V1}/${kind}.csv${query(params)}`, {
    credentials: "include",
    cache: "no-store",
  });
  if (!res.ok) {
    let message = `Export failed (${res.status})`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      // keep the generic message
    }
    throw new ApiError(message, res.status);
  }
  const disposition = res.headers.get("content-disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? `${kind}.csv`;
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
