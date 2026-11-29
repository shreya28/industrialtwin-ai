import type { ForecastPoint, HealthStatus, Prediction, RiskLevel } from "@/lib/api";

/**
 * Failure-risk levels reuse the status palette (warning / serious / critical roles) and are
 * always shown with a text label, never colour alone.
 */
export const RISK_COLOR: Record<RiskLevel, string> = {
  low: "#0ca30c",
  elevated: "#fab219",
  high: "#d03b3b",
};

export const RISK_LABEL: Record<RiskLevel, string> = {
  low: "Low risk",
  elevated: "Elevated risk",
  high: "High risk",
};

const RISK_RANK: Record<RiskLevel, number> = { low: 0, elevated: 1, high: 2 };

export const HEALTH_LABEL: Record<HealthStatus, string> = {
  healthy: "Healthy",
  watch: "Watch",
  maintenance_soon: "Maintenance soon",
  maintenance_now: "Maintenance now",
};

/** Failure risk is a 0..1 ranking score from the model, not a calibrated probability. */
export function formatScore(value: number): string {
  return value.toFixed(2);
}

export function formatPercent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

/** Remaining useful life as shown to people: never more precise than the model is. */
export function formatRul(p: Pick<Prediction, "rul_hours" | "rul_capped" | "degradation">) {
  if (p.rul_hours === null) return "Not estimated"; // only estimated at elevated/high risk
  if (p.rul_capped) return "> 72 h";
  if (p.rul_hours < 1) return "< 1 h";
  return `~${Math.round(p.rul_hours)} h`;
}

/** Keep the newest prediction per machine id. */
export function mergePredictions(
  current: Record<string, Prediction>,
  incoming: Prediction[],
): Record<string, Prediction> {
  let next = current;
  for (const p of incoming) {
    const prev = next[p.machine_id];
    if (prev && Date.parse(prev.created_at) > Date.parse(p.created_at)) continue;
    if (next === current) next = { ...current };
    next[p.machine_id] = p;
  }
  return next;
}

/** Highest risk first, then most degraded; machines without a prediction last. */
export function byRisk(a: Prediction | undefined, b: Prediction | undefined): number {
  if (!a || !b) return a ? -1 : b ? 1 : 0;
  return (
    RISK_RANK[b.failure_risk_level] - RISK_RANK[a.failure_risk_level] ||
    b.failure_risk - a.failure_risk ||
    b.degradation - a.degradation
  );
}

export type ForecastRow = {
  t: number;
  actual?: number;
  predicted?: number;
  /** [low, high] — Recharts draws a range area from a two-value array. */
  band?: [number, number];
};

/**
 * Actual readings followed by the model's forecast. The forecast line starts at the last
 * actual point so the two read as one timeline.
 */
export function forecastRows(
  actual: { t: number; value: number | null }[],
  forecast: ForecastPoint[],
): ForecastRow[] {
  const rows: ForecastRow[] = actual
    .filter((p): p is { t: number; value: number } => p.value !== null)
    .map((p) => ({ t: p.t, actual: p.value }));
  if (!forecast.length) return rows;
  const last = rows.at(-1);
  if (last?.actual !== undefined) {
    last.predicted = last.actual;
    last.band = [last.actual, last.actual];
  }
  for (const f of forecast) {
    rows.push({ t: Date.parse(f.at), predicted: f.value, band: [f.low, f.high] });
  }
  return rows;
}
