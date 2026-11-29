"use client";

import { ArrowUpRight, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { StateBadge } from "@/components/telemetry/state-badge";
import { Sparkline } from "@/components/twin/sparkline";
import { api, type MachineEvent, type MachineSummary, METRIC_KEYS } from "@/lib/api";
import { STATE_LABEL } from "@/lib/status";
import { formatMetric, fromReading, METRIC_META, mergeSeries, type SeriesPoint } from "@/lib/telemetry";

const SPARK_METRICS = ["temperature_c", "vibration_mm_s", "power_kw", "rpm"] as const;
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

/** Details of the selected machine: live values, trends, recent events, link to its page. */
export function MachinePanel({
  machine,
  livePoints,
  onClose,
}: {
  machine: MachineSummary;
  livePoints: SeriesPoint[];
  onClose: () => void;
}) {
  const [history, setHistory] = useState<{ id: string; points: SeriesPoint[] } | null>(null);
  const [events, setEvents] = useState<{ id: string; items: MachineEvent[] } | null>(null);

  // Recent history for the sparklines (live points are merged on top).
  useEffect(() => {
    const controller = new AbortController();
    api.readings(machine.id, HISTORY_MINUTES, controller.signal).then(
      (r) => setHistory({ id: machine.id, points: r.readings.map(fromReading) }),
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
    () => mergeSeries(history?.id === machine.id ? history.points : [], livePoints, 600),
    [history, livePoints, machine.id],
  );
  const v = machine.latest?.metrics;
  const health = machine.latest?.sim_health ?? null;
  const machineEvents = events?.id === machine.id ? events.items : null;

  return (
    <section aria-label={`Selected machine ${machine.machine_id}`} className="space-y-4">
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
          <span className="text-xs text-muted-foreground">{machine.reasons[0]}</span>
        )}
      </div>

      <dl className="grid grid-cols-2 gap-x-4 gap-y-2">
        {METRIC_KEYS.map((k) => (
          <div key={k} className="flex items-baseline justify-between gap-2 border-b border-border/50 pb-1">
            <dt className="text-[11px] text-muted-foreground">{METRIC_META[k].label}</dt>
            <dd className="font-mono text-xs tabular-nums">{formatMetric(k, v?.[k])}</dd>
          </div>
        ))}
        <div className="flex items-baseline justify-between gap-2 border-b border-border/50 pb-1">
          <dt className="text-[11px] text-muted-foreground">Last update</dt>
          <dd className="font-mono text-xs">
            {machine.last_reading_at ? timeFmt.format(new Date(machine.last_reading_at)) : "never"}
          </dd>
        </div>
      </dl>

      <div>
        <div className="flex items-baseline justify-between">
          <p className="text-[11px] text-muted-foreground">Health (simulator ground truth)</p>
          <span className="font-mono text-xs">{health === null ? "n/a" : `${Math.round(health * 100)} %`}</span>
        </div>
        <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-secondary" aria-hidden>
          <div className="h-full rounded-full bg-primary" style={{ width: `${(health ?? 0) * 100}%` }} />
        </div>
        <p className="mt-1 text-[10px] text-muted-foreground">
          Known only to the simulator; real machines will need an estimated health (later milestone).
        </p>
      </div>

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
          <p className="text-xs text-muted-foreground">No state changes or outages.</p>
        ) : (
          <ul className="space-y-1">
            {machineEvents.slice(0, 6).map((e) => (
              <li key={`${e.time}-${e.kind}`} className="flex gap-2 text-xs">
                <time className="shrink-0 font-mono text-muted-foreground" dateTime={e.time}>
                  {timeFmt.format(new Date(e.time))}
                </time>
                <span>{describeEvent(e)}</span>
              </li>
            ))}
          </ul>
        )}
        <p className="mt-1 text-[10px] text-muted-foreground">
          Rule-based (limits and reporting gaps). ML anomaly detection is a later milestone.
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
