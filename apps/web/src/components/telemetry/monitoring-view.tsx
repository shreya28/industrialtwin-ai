"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ConnectionPill } from "@/components/telemetry/connection-pill";
import { MachineTable } from "@/components/telemetry/machine-table";
import { MetricCards } from "@/components/telemetry/metric-cards";
import { MetricChart } from "@/components/telemetry/metric-chart";
import { StateBadge } from "@/components/telemetry/state-badge";
import {
  api,
  type DashboardOverview,
  type MachineDetail,
  type MachineSummary,
  type MetricKey,
} from "@/lib/api";
import { type LiveEvent, useLiveStream } from "@/lib/live";
import {
  applyEvent,
  type Filters,
  filterMachines,
  fromReading,
  mergeSeries,
  type SeriesPoint,
  toPoint,
} from "@/lib/telemetry";

const CHART_METRICS: MetricKey[] = [
  "temperature_c",
  "vibration_mm_s",
  "pressure_bar",
  "power_kw",
  "rpm",
  "utilization_pct",
];
const HISTORY_MINUTES = 10;
const MAX_POINTS = 1_200;
const OVERVIEW_THROTTLE_MS = 2_000;

export function MonitoringView() {
  const [machines, setMachines] = useState<MachineSummary[]>([]);
  const [overview, setOverview] = useState<DashboardOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filters, setFilters] = useState<Filters>({ machineType: "all", state: "all" });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<MachineDetail | null>(null);
  const [series, setSeries] = useState<SeriesPoint[]>([]);
  const lastOverviewFetch = useRef(0);
  const selectedRef = useRef<string | null>(null);

  const refreshOverview = useCallback(() => {
    lastOverviewFetch.current = Date.now();
    api.overview().then(setOverview, () => undefined);
  }, []);

  // Initial snapshot over REST; the WebSocket keeps it current afterwards.
  useEffect(() => {
    const controller = new AbortController();
    Promise.all([api.machines(controller.signal), api.overview(controller.signal)]).then(
      ([page, ov]) => {
        setMachines(page.items);
        setOverview(ov);
        setError(null);
        lastOverviewFetch.current = Date.now();
        setSelectedId((cur) => cur ?? page.items.find((m) => m.latest)?.id ?? page.items[0]?.id ?? null);
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Failed to load");
      },
    );
    // Fallback refresh, e.g. if no readings arrive but machines go offline.
    const timer = setInterval(refreshOverview, 10_000);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [refreshOverview]);

  // Selected machine: limits + recent history, then live points are merged in.
  useEffect(() => {
    selectedRef.current = selectedId;
    if (!selectedId) return;
    const controller = new AbortController();
    Promise.all([
      api.machine(selectedId, controller.signal),
      api.readings(selectedId, HISTORY_MINUTES, controller.signal),
    ]).then(
      ([d, history]) => {
        setDetail(d);
        // Merge, don't replace: live points may have arrived while history loaded.
        setSeries((cur) => mergeSeries(cur, history.readings.map(fromReading), MAX_POINTS));
      },
      () => undefined,
    );
    return () => controller.abort();
  }, [selectedId]);

  const onEvent = useCallback(
    (event: LiveEvent) => {
      setMachines((cur) => applyEvent(cur, event));
      if (event.type === "readings") {
        const mine = event.items.filter((i) => i.id === selectedRef.current);
        if (mine.length) {
          setSeries((cur) =>
            mergeSeries(cur, mine.map((i) => toPoint(i.time, i.metrics)), MAX_POINTS),
          );
        }
      }
      if (
        (event.type === "readings" || event.type === "state") &&
        Date.now() - lastOverviewFetch.current > OVERVIEW_THROTTLE_MS
      ) {
        refreshOverview();
      }
    },
    [refreshOverview],
  );
  const connection = useLiveStream(onEvent);

  const select = (id: string) => {
    if (id === selectedId) return;
    setSeries([]);
    setDetail(null);
    setSelectedId(id);
  };

  const visible = useMemo(() => filterMachines(machines, filters), [machines, filters]);
  const selected = machines.find((m) => m.id === selectedId) ?? null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="font-mono text-xs uppercase tracking-[0.2em] text-accent">Live monitoring</p>
          <h2 className="mt-1 text-xl font-semibold tracking-tight md:text-2xl">Fleet telemetry</h2>
        </div>
        <ConnectionPill state={connection} />
      </div>

      {error && (
        <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm">
          Could not load telemetry: {error}. Is the API running?
        </p>
      )}

      <MetricCards overview={overview} />

      <MachineTable
        machines={visible}
        total={machines.length}
        filters={filters}
        onFiltersChange={setFilters}
        selectedId={selectedId}
        onSelect={select}
      />

      {selected && (
        <section aria-label={`Sensor readings for ${selected.machine_id}`} className="space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="text-sm font-semibold">
              <span className="font-mono text-accent">{selected.machine_id}</span> · {selected.name}
            </h2>
            <StateBadge state={selected.state} />
            {selected.reasons[0] && (
              <span className="text-xs text-muted-foreground">{selected.reasons[0]}</span>
            )}
            <span className="ml-auto font-mono text-[11px] text-muted-foreground">
              last {HISTORY_MINUTES} min · {series.length} points
            </span>
          </div>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {CHART_METRICS.map((metric) => (
              <MetricChart
                key={metric}
                metric={metric}
                points={series}
                limit={detail?.limits[metric]}
              />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
