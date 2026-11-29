"use client";

import { BrainCircuit } from "lucide-react";
import { useEffect, useState } from "react";

import { ForecastChart } from "@/components/predictions/forecast-chart";
import { RiskBadge } from "@/components/predictions/risk-badge";
import { api, ApiError, type HealthAssessment } from "@/lib/api";
import { formatPercent, formatRul, formatScore, HEALTH_LABEL } from "@/lib/predictions";
import type { SeriesPoint } from "@/lib/telemetry";

const timeFmt = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-md border border-border bg-background/40 px-3 py-2">
      <p className="text-[11px] uppercase tracking-wide text-muted-foreground">{label}</p>
      <p className="font-mono text-lg font-semibold tabular-nums">{value}</p>
      {hint && <p className="text-[11px] text-muted-foreground">{hint}</p>}
    </div>
  );
}

type Load =
  | { kind: "loading" }
  | { kind: "none"; message: string }
  | { kind: "ready"; health: HealthAssessment };

/**
 * Model view of one machine: health assessment, failure risk, remaining life and the
 * temperature/vibration forecasts over the measured series. ``predictionId`` (from live
 * events) triggers a refresh whenever a new prediction is stored.
 */
export function MachineInsight({
  machineId,
  predictionId,
  series,
  compact = false,
}: {
  machineId: string;
  predictionId?: string;
  series: SeriesPoint[];
  compact?: boolean;
}) {
  const [load, setLoad] = useState<Load>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    api.predictions.health(machineId, controller.signal).then(
      (health) => setLoad({ kind: "ready", health }),
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setLoad({
          kind: "none",
          message:
            err instanceof ApiError && err.status === 404
              ? "No prediction yet. The model needs a trained bundle and at least 30 minutes of recent readings."
              : err instanceof Error
                ? err.message
                : "Prediction unavailable",
        });
      },
    );
    return () => controller.abort();
  }, [machineId, predictionId]);

  if (load.kind !== "ready") {
    return (
      <div className="flex items-start gap-2 rounded-lg border border-dashed border-border p-4 text-sm text-muted-foreground">
        <BrainCircuit className="mt-0.5 size-4 shrink-0 text-accent" aria-hidden />
        {load.kind === "loading" ? "Loading prediction…" : load.message}
      </div>
    );
  }

  const { health } = load;
  const p = health.prediction;
  const temps = series.map((s) => ({ t: s.t, value: s.temperature_c }));
  const vibs = series.map((s) => ({ t: s.t, value: s.vibration_mm_s }));

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <RiskBadge level={p.failure_risk_level} score={p.failure_risk} />
        <span className="rounded-md border border-border px-2 py-0.5 text-xs">
          {HEALTH_LABEL[health.status]}
        </span>
        <span className="text-xs text-muted-foreground">
          Confidence {p.confidence} · data {formatPercent(p.data_completeness)} · model{" "}
          <span className="font-mono">{p.model_version}</span> ·{" "}
          {timeFmt.format(Date.parse(p.created_at))}
          {health.stale && " · stale"}
        </span>
      </div>
      <p className="text-sm">{health.summary}</p>
      <div className={compact ? "grid grid-cols-2 gap-2" : "grid grid-cols-2 gap-2 lg:grid-cols-4"}>
        <Stat label="Health score" value={`${Math.round(health.health_score)}`} hint="100 = new" />
        <Stat
          label="Risk score (24 h)"
          value={formatScore(p.failure_risk)}
          hint="0–1, not a probability"
        />
        <Stat label="Degradation" value={formatPercent(p.degradation)} hint="fails near 65%" />
        <Stat
          label="Remaining life"
          value={formatRul(p)}
          hint={p.rul_hours === null ? "estimated at elevated risk" : "rough estimate"}
        />
      </div>
      <div className={compact ? "grid gap-3" : "grid gap-3 lg:grid-cols-2"}>
        <ForecastChart
          title="Temperature"
          unit="°C"
          actual={temps}
          forecast={p.temperature_forecast}
          height={compact ? 140 : 180}
        />
        <ForecastChart
          title="Vibration"
          unit="mm/s"
          actual={vibs}
          forecast={p.vibration_forecast}
          height={compact ? 140 : 180}
        />
      </div>
    </div>
  );
}
