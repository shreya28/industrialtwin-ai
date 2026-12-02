"use client";

import { ArrowUpRight, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { StatusBadge } from "@/components/anomalies/badges";
import { RiskBadge } from "@/components/predictions/risk-badge";
import { MachineRecommendations } from "@/components/simulation/machine-recommendations";
import { SimTag } from "@/components/simulation/shared";
import { StateBadge } from "@/components/telemetry/state-badge";
import { Sparkline } from "@/components/twin/sparkline";
import {
  api,
  type MachineEvent,
  type MachineSummary,
  METRIC_KEYS,
  type Prediction,
  type AnomalyAssessment,
} from "@/lib/api";
import { CATEGORY_LABEL, contributionText } from "@/lib/anomalies";
import { formatRul } from "@/lib/predictions";
import { STATE_LABEL } from "@/lib/status";
import {
  formatMetric,
  fromReading,
  METRIC_META,
  mergeSeries,
  type SeriesPoint,
} from "@/lib/telemetry";

const SPARK_METRICS = [
  "temperature_c",
  "vibration_mm_s",
  "power_kw",
  "rpm",
] as const;
const HISTORY_MINUTES = 5;

const timeFmt = new Intl.DateTimeFormat(undefined, {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

function describeEvent(e: MachineEvent): string {
  if (e.kind === "offline") {
    const secs = Math.round(e.duration_s ?? 0);
    return `No telemetry for ${secs} s, resumed ${e.to_state ? STATE_LABEL[e.to_state].toLowerCase() : ""}`;
  }
  return `${e.from_state ? STATE_LABEL[e.from_state] : "?"} → ${e.to_state ? STATE_LABEL[e.to_state] : "?"}`;
}

function HealthBar({
  label,
  value,
  className,
}: {
  label: string;
  value: number | null;
  className: string;
}) {
  return (
    <div>
      <div className="flex items-baseline justify-between">
        <p className="text-[11px] text-muted-foreground">{label}</p>
        <span className="font-mono text-xs">
          {value === null ? "n/a" : `${Math.round(value * 100)} %`}
        </span>
      </div>
      <div
        className="mt-1 h-1.5 overflow-hidden rounded-full bg-secondary"
        aria-hidden
      >
        <div
          className={`h-full rounded-full ${className}`}
          style={{ width: `${(value ?? 0) * 100}%` }}
        />
      </div>
    </div>
  );
}

/** Details of the selected machine: live values, trends, recent events, link to its page. */
export function MachinePanel({
  machine,
  livePoints,
  prediction,
  assessment,
  onClose,
}: {
  machine: MachineSummary;
  livePoints: SeriesPoint[];
  prediction?: Prediction;
  assessment?: AnomalyAssessment;
  onClose: () => void;
}) {
  const [history, setHistory] = useState<{
    id: string;
    points: SeriesPoint[];
  } | null>(null);
  const [events, setEvents] = useState<{
    id: string;
    items: MachineEvent[];
  } | null>(null);

  // Recent history for the sparklines (live points are merged on top).
  useEffect(() => {
    const controller = new AbortController();
    api.readings(machine.id, HISTORY_MINUTES, controller.signal).then(
      (r) =>
        setHistory({ id: machine.id, points: r.readings.map(fromReading) }),
      () => undefined,
    );
    return () => controller.abort();
  }, [machine.id]);

  // Events: reload when the machine or its state changes.
  useEffect(() => {
    const controller = new AbortController();
    api.events(machine.id, controller.signal).then(
      (items) => setEvents({ id: machine.id, items }),
      () => undefined,
    );
    return () => controller.abort();
  }, [machine.id, machine.state]);

  const points = useMemo(
    () =>
      mergeSeries(
        history?.id === machine.id ? history.points : [],
        livePoints,
        600,
      ),
    [history, livePoints, machine.id],
  );
  const v = machine.latest?.metrics;
  const health = machine.latest?.sim_health ?? null;
  const machineEvents = events?.id === machine.id ? events.items : null;

  return (
    <section
      aria-label={`Selected machine ${machine.machine_id}`}
      className="space-y-4"
    >
      <header className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="font-mono text-xs text-accent">{machine.machine_id}</p>
          <h2 className="truncate text-base font-semibold">{machine.name}</h2>
          <p className="text-xs capitalize text-muted-foreground">
            {machine.machine_type} · {machine.factory_id}
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded-md p-1 text-muted-foreground hover:bg-secondary hover:text-foreground"
          aria-label="Clear selection"
        >
          <X className="size-4" />
        </button>
      </header>

      <div className="flex flex-wrap items-center gap-2">
        <StateBadge state={machine.state} />
        {machine.reasons[0] && (
          <span className="text-xs text-muted-foreground">
            {machine.reasons[0]}
          </span>
        )}
      </div>

      <dl className="grid grid-cols-2 gap-x-4 gap-y-2">
        {METRIC_KEYS.map((k) => (
          <div
            key={k}
            className="flex items-baseline justify-between gap-2 border-b border-border/50 pb-1"
          >
            <dt className="text-[11px] text-muted-foreground">
              {METRIC_META[k].label}
            </dt>
            <dd className="font-mono text-xs tabular-nums">
              {formatMetric(k, v?.[k])}
            </dd>
          </div>
        ))}
        <div className="flex items-baseline justify-between gap-2 border-b border-border/50 pb-1">
          <dt className="text-[11px] text-muted-foreground">Last update</dt>
          <dd className="font-mono text-xs">
            {machine.last_reading_at
              ? timeFmt.format(new Date(machine.last_reading_at))
              : "never"}
          </dd>
        </div>
      </dl>

      <section
        aria-label="Anomaly status"
        className="space-y-1.5 rounded-md border border-border bg-background/40 p-3"
      >
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-xs font-semibold">Anomaly detection</h3>
          {assessment && <StatusBadge status={assessment.status} />}
        </div>
        {assessment ? (
          <>
            {assessment.alert && (
              <p className="text-xs font-medium text-[#d03b3b]">
                Investigation alert
              </p>
            )}
            <p className="text-xs text-muted-foreground">
              {assessment.severity === "normal"
                ? "No unusual behaviour at this load."
                : `${CATEGORY_LABEL[assessment.category] ?? assessment.category}: ${contributionText(assessment.contributions)}`}
            </p>
          </>
        ) : (
          <p className="text-xs text-muted-foreground">Not assessed yet.</p>
        )}
      </section>

      <section
        aria-label="AI prediction"
        className="space-y-2 rounded-md border border-border bg-background/40 p-3"
      >
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-xs font-semibold">AI prediction</h3>
          {prediction && (
            <RiskBadge
              level={prediction.failure_risk_level}
              score={prediction.failure_risk}
            />
          )}
        </div>
        {prediction ? (
          <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
            <dt className="text-muted-foreground">Remaining life</dt>
            <dd className="text-right font-mono">{formatRul(prediction)}</dd>
            <dt className="text-muted-foreground">Temp. in 60 min</dt>
            <dd className="text-right font-mono">
              {prediction.temperature_forecast.at(-1)?.value.toFixed(1) ?? "—"}{" "}
              °C
            </dd>
            <dt className="text-muted-foreground">Vib. in 60 min</dt>
            <dd className="text-right font-mono">
              {prediction.vibration_forecast.at(-1)?.value.toFixed(2) ?? "—"}{" "}
              mm/s
            </dd>
            <dt className="text-muted-foreground">Confidence</dt>
            <dd className="text-right">{prediction.confidence}</dd>
          </dl>
        ) : (
          <p className="text-xs text-muted-foreground">
            No prediction yet (needs a trained model and 30 min of readings).
          </p>
        )}
        {/* Model estimate vs the simulator's hidden ground truth (never used as a feature). */}
        <HealthBar
          label="Health (model estimate)"
          value={prediction ? 1 - prediction.degradation : null}
          className="bg-accent"
        />
        <HealthBar
          label="Health (simulator ground truth)"
          value={health}
          className="bg-primary"
        />
        <p className="text-[10px] text-muted-foreground">
          Ground truth exists only in simulation; on real machines only the
          estimate would be available.{" "}
          <Link href="/insights" className="text-accent hover:underline">
            AI Insights
          </Link>
        </p>
      </section>

      <section
        aria-label="Simulated optimisation"
        className="space-y-2 rounded-md border border-dashed border-accent/50 bg-background/40 p-3"
      >
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-xs font-semibold">Twin simulation</h3>
          <SimTag />
        </div>
        <MachineRecommendations machineId={machine.id} compact />
      </section>

      <div className="grid grid-cols-2 gap-2">
        {SPARK_METRICS.map((k) => (
          <Sparkline key={k} metric={k} points={points} />
        ))}
      </div>

      <div>
        <h3 className="mb-1.5 text-xs font-semibold">Recent events (24 h)</h3>
        {machineEvents === null ? (
          <p className="text-xs text-muted-foreground">Loading…</p>
        ) : machineEvents.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            No state changes or outages.
          </p>
        ) : (
          <ul className="space-y-1">
            {machineEvents.slice(0, 6).map((e) => (
              <li key={`${e.time}-${e.kind}`} className="flex gap-2 text-xs">
                <time
                  className="shrink-0 font-mono text-muted-foreground"
                  dateTime={e.time}
                >
                  {timeFmt.format(new Date(e.time))}
                </time>
                <span>{describeEvent(e)}</span>
              </li>
            ))}
          </ul>
        )}
        <p className="mt-1 text-[10px] text-muted-foreground">
          Rule-based (limits and reporting gaps). ML anomaly detection is a
          later milestone.
        </p>
      </div>

      <Link
        href={`/machines/${machine.id}`}
        className="inline-flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-xs font-medium hover:bg-secondary"
      >
        Open machine page <ArrowUpRight className="size-3.5" aria-hidden />
      </Link>
    </section>
  );
}
