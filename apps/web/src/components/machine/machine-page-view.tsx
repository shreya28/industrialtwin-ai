"use client";

import { ArrowLeft, Boxes } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { MachineAnomalies } from "@/components/anomalies/machine-anomalies";
import { DiagnosisPanel } from "@/components/copilot/diagnosis-panel";
import { MachineOperationsSection } from "@/components/operations/machine-operations";
import { MachineInsight } from "@/components/predictions/machine-insight";
import { MachineRecommendations } from "@/components/simulation/machine-recommendations";
import { ConnectionPill } from "@/components/telemetry/connection-pill";
import { MetricChart } from "@/components/telemetry/metric-chart";
import { StateBadge } from "@/components/telemetry/state-badge";
import {
  type AnomalyAssessment,
  api,
  type MachineDetail,
  type MachineEvent,
  METRIC_KEYS,
} from "@/lib/api";
import { type LiveEvent, useLiveStream } from "@/lib/live";
import { STATE_LABEL } from "@/lib/status";
import {
  applyEvent,
  formatMetric,
  fromReading,
  mergeSeries,
  METRIC_META,
  type SeriesPoint,
  toPoint,
} from "@/lib/telemetry";

const HISTORY_MINUTES = 30;
const MAX_POINTS = 3_000;

const timeFmt = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "medium",
});

function fmtLimit(v: number | null | undefined) {
  return v === null || v === undefined ? "—" : String(v);
}

/** Full page for one machine: live values, all seven metrics over 30 minutes, events, limits. */
export function MachinePageView() {
  const { id } = useParams<{ id: string }>();
  const [machine, setMachine] = useState<MachineDetail | null>(null);
  const [series, setSeries] = useState<SeriesPoint[]>([]);
  const [events, setEvents] = useState<MachineEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [predictionId, setPredictionId] = useState<string | undefined>(
    undefined,
  );
  const [assessment, setAssessment] = useState<AnomalyAssessment | undefined>(
    undefined,
  );

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      api.machine(id, controller.signal),
      api.readings(id, HISTORY_MINUTES, controller.signal),
      api.events(id, controller.signal),
    ]).then(
      ([d, r, e]) => {
        setMachine(d);
        setSeries((cur) =>
          mergeSeries(cur, r.readings.map(fromReading), MAX_POINTS),
        );
        setEvents(e);
      },
      (err: unknown) => {
        if (!controller.signal.aborted)
          setError(err instanceof Error ? err.message : "Failed to load");
      },
    );
    return () => controller.abort();
  }, [id]);

  const onEvent = useCallback(
    (event: LiveEvent) => {
      setMachine((cur) =>
        cur
          ? ({ ...cur, ...applyEvent([cur], event)[0] } as MachineDetail)
          : cur,
      );
      if (event.type === "anomalies") {
        const mine = event.items.find((a) => a.machine_id === id);
        if (mine) setAssessment(mine);
      }
      if (event.type === "predictions") {
        const mine = event.items.find((p) => p.machine_id === id);
        if (mine) setPredictionId(mine.id);
      }
      if (event.type === "readings") {
        const mine = event.items.filter((i) => i.id === id);
        if (mine.length) {
          setSeries((cur) =>
            mergeSeries(
              cur,
              mine.map((i) => toPoint(i.time, i.metrics)),
              MAX_POINTS,
            ),
          );
        }
      }
    },
    [id],
  );
  const connection = useLiveStream(onEvent);

  // Refresh events when the state changes.
  const state = machine?.state;
  useEffect(() => {
    if (!state) return;
    const controller = new AbortController();
    api.events(id, controller.signal).then(setEvents, () => undefined);
    return () => controller.abort();
  }, [id, state]);

  if (error) {
    return (
      <p
        role="alert"
        className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm"
      >
        Could not load this machine: {error}.{" "}
        <Link href="/twin" className="underline">
          Back to the digital twin
        </Link>
      </p>
    );
  }
  if (!machine)
    return <p className="text-sm text-muted-foreground">Loading machine…</p>;

  const v = machine.latest?.metrics;
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-3">
        <Link
          href="/twin"
          className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="size-3.5" aria-hidden /> Digital twin
        </Link>
        <span className="ml-auto">
          <ConnectionPill state={connection} />
        </span>
      </div>

      <header className="space-y-2">
        <p className="font-mono text-xs text-accent">
          {machine.factory_id} / {machine.machine_id}
        </p>
        <h2 className="text-2xl font-semibold tracking-tight">
          {machine.name}
        </h2>
        <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
          <span className="capitalize">{machine.machine_type}</span>
          {machine.manufacturer && (
            <span>
              · {machine.manufacturer} {machine.model}
            </span>
          )}
          {machine.rated_power_kw && <span>· {machine.rated_power_kw} kW</span>}
          {machine.rated_speed_rpm && (
            <span>· {machine.rated_speed_rpm} rpm rated</span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <StateBadge state={machine.state} />
          {machine.reasons.slice(0, 3).map((r) => (
            <span key={r} className="text-xs text-muted-foreground">
              {r}
            </span>
          ))}
        </div>
      </header>

      <DiagnosisPanel machineId={machine.id} />

      <section
        aria-label="Current values"
        className="grid grid-cols-2 gap-3 sm:grid-cols-4 xl:grid-cols-8"
      >
        {METRIC_KEYS.map((k) => (
          <div
            key={k}
            className="rounded-lg border border-border bg-card/70 p-3"
          >
            <p className="text-[11px] text-muted-foreground">
              {METRIC_META[k].label}
            </p>
            <p className="font-mono text-sm font-semibold tabular-nums">
              {formatMetric(k, v?.[k])}
            </p>
          </div>
        ))}
        <div className="rounded-lg border border-border bg-card/70 p-3">
          <p className="text-[11px] text-muted-foreground">Last update</p>
          <p className="font-mono text-xs">
            {machine.last_reading_at
              ? timeFmt.format(new Date(machine.last_reading_at))
              : "never"}
          </p>
        </div>
      </section>

      <section
        id="operations"
        className="scroll-mt-20 rounded-lg border border-border bg-card/70 p-4"
        aria-label="Alerts, incidents and maintenance"
      >
        <h3 className="text-sm font-semibold">Alerts, incidents &amp; maintenance</h3>
        <p className="mb-3 text-[11px] text-muted-foreground">
          Raised automatically from sensor limits, predictions and anomaly detection; see
          Operations and Maintenance for the full lists.
        </p>
        <MachineOperationsSection machineId={id} />
      </section>

      <section
        id="predictions"
        className="scroll-mt-20 rounded-lg border border-border bg-card/70 p-4"
        aria-label="AI predictions"
      >
        <h3 className="text-sm font-semibold">AI predictions</h3>
        <p className="mb-3 text-[11px] text-muted-foreground">
          From models trained on simulated run-to-failure history (see AI
          Insights for how they were evaluated). Not validated on real
          equipment.
        </p>
        <MachineInsight
          machineId={id}
          predictionId={predictionId}
          series={series}
        />
      </section>

      <section
        id="anomalies"
        className="scroll-mt-20 rounded-lg border border-border bg-card/70 p-4"
        aria-label="Anomaly detection"
      >
        <h3 className="text-sm font-semibold">Anomaly detection</h3>
        <p className="mb-3 text-[11px] text-muted-foreground">
          Multivariate comparison with this machine type&apos;s normal behaviour
          at the current load (Isolation Forest, Mahalanobis, autoencoder; 2 of
          3 must agree). Trained on simulated data.
        </p>
        <MachineAnomalies machineId={id} live={assessment} />
      </section>

      <section
        className="rounded-lg border border-border bg-card/70 p-4"
        aria-label="Optimisation recommendations"
      >
        <h3 className="text-sm font-semibold">Optimisation recommendations</h3>
        <p className="mb-3 text-[11px] text-muted-foreground">
          Simulated on the digital twin from this machine&apos;s nameplate data. Not a
          measurement; physical control is disabled, so applying a change is an operator
          decision.
        </p>
        <MachineRecommendations machineId={id} />
      </section>

      <section
        aria-label="Trends"
        className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3"
      >
        {METRIC_KEYS.map((k) => (
          <MetricChart
            key={k}
            metric={k}
            points={series}
            limit={machine.limits[k]}
          />
        ))}
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <section
          className="rounded-lg border border-border bg-card/70 p-4"
          aria-label="Recent events"
        >
          <h3 className="text-sm font-semibold">Recent events (24 h)</h3>
          <p className="mb-2 text-[11px] text-muted-foreground">
            State changes and reporting gaps, from stored readings. Not ML
            anomaly detection.
          </p>
          {events.length === 0 ? (
            <p className="text-xs text-muted-foreground">None.</p>
          ) : (
            <ul className="space-y-1 text-xs">
              {events.map((e) => (
                <li key={`${e.time}-${e.kind}`} className="flex gap-3">
                  <time
                    className="shrink-0 font-mono text-muted-foreground"
                    dateTime={e.time}
                  >
                    {timeFmt.format(new Date(e.time))}
                  </time>
                  <span>
                    {e.kind === "offline"
                      ? `No telemetry for ${Math.round(e.duration_s ?? 0)} s`
                      : `${e.from_state ? STATE_LABEL[e.from_state] : "?"} → ${e.to_state ? STATE_LABEL[e.to_state] : "?"}`}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section
          className="rounded-lg border border-border bg-card/70 p-4"
          aria-label="Operating limits"
        >
          <h3 className="mb-2 text-sm font-semibold">Operating limits</h3>
          <table className="w-full text-left text-xs">
            <thead className="text-muted-foreground">
              <tr>
                <th className="py-1 font-medium">Metric</th>
                <th className="py-1 text-right font-medium">Alarm low</th>
                <th className="py-1 text-right font-medium">Warn low</th>
                <th className="py-1 text-right font-medium">Warn high</th>
                <th className="py-1 text-right font-medium">Alarm high</th>
              </tr>
            </thead>
            <tbody className="font-mono">
              {METRIC_KEYS.map((k) => {
                const l = machine.limits[k];
                return (
                  <tr key={k} className="border-t border-border/50">
                    <td className="py-1 font-sans">
                      {METRIC_META[k].label}{" "}
                      <span className="text-muted-foreground">
                        ({METRIC_META[k].unit})
                      </span>
                    </td>
                    <td className="py-1 text-right">
                      {fmtLimit(l?.alarm_low)}
                    </td>
                    <td className="py-1 text-right">{fmtLimit(l?.warn_low)}</td>
                    <td className="py-1 text-right">
                      {fmtLimit(l?.warn_high)}
                    </td>
                    <td className="py-1 text-right">
                      {fmtLimit(l?.alarm_high)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </section>
      </div>

      <Link
        href="/twin"
        className="inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground"
      >
        <Boxes className="size-3.5" aria-hidden /> View in the digital twin
      </Link>
    </div>
  );
}
