"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  api,
  type DashboardOverview,
  type Limit,
  type MachineSummary,
  type AnomalyAssessment,
  type Prediction,
} from "@/lib/api";
import {
  type ConnectionState,
  type LiveEvent,
  useLiveStream,
} from "@/lib/live";
import { mergeAssessments } from "@/lib/anomalies";
import { mergePredictions } from "@/lib/predictions";
import {
  applyEvent,
  mergeSeries,
  type SeriesPoint,
  toPoint,
} from "@/lib/telemetry";

const HISTORY_POINTS = 300; // per machine, ~5 min at 1 Hz
const OVERVIEW_THROTTLE_MS = 2_000;

export type FleetState = {
  machines: MachineSummary[];
  /** Operating limits per machine id, per metric (from GET /machines/{id}). */
  limits: Record<string, Partial<Record<string, Limit>>>;
  overview: DashboardOverview | null;
  /** Latest model prediction per machine id (absent until a model has run). */
  predictions: Record<string, Prediction>;
  /** Latest anomaly assessment per machine id (milestone 5; absent without that layer). */
  assessments: Record<string, AnomalyAssessment>;
  connection: ConnectionState;
  loading: boolean;
  error: string | null;
  /** Recent live points per machine id (received since the page opened). */
  history: (id: string) => SeriesPoint[];
  /** Increments whenever history changes, so consumers can re-render. */
  historyVersion: number;
};

/**
 * Live fleet state for the twin: a REST snapshot, then WebSocket events. On every
 * reconnect the snapshot is fetched again, so nothing missed while disconnected lingers.
 */
export function useFleet(): FleetState {
  const [machines, setMachines] = useState<MachineSummary[]>([]);
  const [limits, setLimits] = useState<FleetState["limits"]>({});
  const [overview, setOverview] = useState<DashboardOverview | null>(null);
  const [predictions, setPredictions] = useState<Record<string, Prediction>>(
    {},
  );
  const [assessments, setAssessments] = useState<
    Record<string, AnomalyAssessment>
  >({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [historyVersion, setHistoryVersion] = useState(0);
  const historyRef = useRef(new Map<string, SeriesPoint[]>());
  const lastOverview = useRef(0);
  const knownLimits = useRef(new Set<string>());

  const refreshOverview = useCallback(() => {
    lastOverview.current = Date.now();
    api.overview().then(setOverview, () => undefined);
  }, []);

  // Fetch only; state is applied in promise callbacks (never synchronously in an effect).
  const fetchSnapshot = useCallback(async (signal?: AbortSignal) => {
    const [page, ov, latest, assessed] = await Promise.all([
      api.machines(signal),
      api.overview(signal),
      // Predictions are optional: no trained model must not break the live view.
      api.predictions.latest(signal).catch(() => [] as Prediction[]),
      api.anomalies.latest(signal).catch(() => [] as AnomalyAssessment[]),
    ]);
    // Limits change rarely: fetch them once per machine.
    const missing = page.items.filter((m) => !knownLimits.current.has(m.id));
    const details = await Promise.all(
      missing.map((m) => api.machine(m.id, signal)),
    );
    return { page, ov, details, latest, assessed };
  }, []);

  const resync = useCallback(
    (signal?: AbortSignal) =>
      fetchSnapshot(signal).then(
        ({ page, ov, details, latest, assessed }) => {
          setMachines(page.items);
          setPredictions((cur) => mergePredictions(cur, latest));
          setAssessments((cur) => mergeAssessments(cur, assessed));
          setOverview(ov);
          setError(null);
          setLoading(false);
          lastOverview.current = Date.now();
          for (const d of details) knownLimits.current.add(d.id);
          if (details.length) {
            setLimits((cur) => ({
              ...cur,
              ...Object.fromEntries(details.map((d) => [d.id, d.limits])),
            }));
          }
        },
        (err: unknown) => {
          if (signal?.aborted) return;
          setError(err instanceof Error ? err.message : "Failed to load");
          setLoading(false);
        },
      ),
    [fetchSnapshot],
  );

  useEffect(() => {
    const controller = new AbortController();
    void resync(controller.signal);
    const timer = setInterval(refreshOverview, 10_000); // offline changes, e.g. no events
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [resync, refreshOverview]);

  const onEvent = useCallback(
    (event: LiveEvent) => {
      setMachines((cur) => applyEvent(cur, event));
      if (event.type === "predictions")
        setPredictions((cur) => mergePredictions(cur, event.items));
      if (event.type === "anomalies")
        setAssessments((cur) => mergeAssessments(cur, event.items));
      if (event.type === "readings") {
        for (const item of event.items) {
          const cur = historyRef.current.get(item.id) ?? [];
          historyRef.current.set(
            item.id,
            mergeSeries(
              cur,
              [toPoint(item.time, item.metrics)],
              HISTORY_POINTS,
            ),
          );
        }
        setHistoryVersion((v) => v + 1);
      }
      if (
        (event.type === "readings" || event.type === "state") &&
        Date.now() - lastOverview.current > OVERVIEW_THROTTLE_MS
      ) {
        refreshOverview();
      }
    },
    [refreshOverview],
  );
  const connection = useLiveStream(onEvent);

  // Re-sync after a reconnect (events sent while we were disconnected are gone).
  const previous = useRef<ConnectionState>(connection);
  useEffect(() => {
    if (connection === "open" && previous.current === "reconnecting")
      void resync();
    previous.current = connection;
  }, [connection, resync]);

  const history = useCallback(
    (id: string) => historyRef.current.get(id) ?? [],
    [],
  );

  return {
    machines,
    limits,
    overview,
    predictions,
    assessments,
    connection,
    loading,
    error,
    history,
    historyVersion,
  };
}
