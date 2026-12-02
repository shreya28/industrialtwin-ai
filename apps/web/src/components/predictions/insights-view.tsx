"use client";

import { Loader2, Play } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { MachineInsight } from "@/components/predictions/machine-insight";
import { ModelPerformance } from "@/components/predictions/model-performance";
import { RiskBadge } from "@/components/predictions/risk-badge";
import { ConnectionPill } from "@/components/telemetry/connection-pill";
import { StateBadge } from "@/components/telemetry/state-badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api, type ModelInfo } from "@/lib/api";
import { byRisk, formatPercent, formatRul } from "@/lib/predictions";
import { fromReading, mergeSeries, type SeriesPoint } from "@/lib/telemetry";
import { useFleet } from "@/lib/use-fleet";

const HISTORY_MINUTES = 120;
const MAX_POINTS = 4_000;

export function InsightsView() {
  const { can } = useAuth();
  const fleet = useFleet();
  const [model, setModel] = useState<ModelInfo | null>(null);
  const [modelError, setModelError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [series, setSeries] = useState<SeriesPoint[]>([]);
  const [running, setRunning] = useState(false);
  const [runMessage, setRunMessage] = useState<string | null>(null);

  const loadModel = useCallback((signal?: AbortSignal) => {
    api.model(signal).then(
      (m) => {
        setModel(m);
        setModelError(null);
      },
      (err: unknown) => {
        if (!signal?.aborted) setModelError(err instanceof Error ? err.message : "Failed to load");
      },
    );
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    loadModel(controller.signal);
    return () => controller.abort();
  }, [loadModel]);

  const rows = useMemo(
    () =>
      [...fleet.machines].sort(
        (a, b) =>
          byRisk(fleet.predictions[a.id], fleet.predictions[b.id]) ||
          a.machine_id.localeCompare(b.machine_id),
      ),
    [fleet.machines, fleet.predictions],
  );
  // Default to the riskiest machine; keep the user's choice afterwards.
  const active = selected ?? rows[0]?.id ?? null;
  const activeMachine = rows.find((m) => m.id === active);

  // Measured history for the selected machine, then live points as they arrive.
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    api.readings(active, HISTORY_MINUTES, controller.signal).then(
      (r) => setSeries(mergeSeries([], r.readings.map(fromReading), MAX_POINTS)),
      () => undefined,
    );
    return () => controller.abort();
  }, [active]);
  const live = active ? fleet.history(active) : [];
  const combined = useMemo(
    () => mergeSeries(series, live, MAX_POINTS),
    // historyVersion changes whenever live points arrive.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [series, fleet.historyVersion, active],
  );

  async function runNow() {
    setRunning(true);
    setRunMessage(null);
    try {
      const res = await api.predictions.run();
      setRunMessage(`Predicted ${res.predicted} machine${res.predicted === 1 ? "" : "s"}.`);
    } catch (err) {
      setRunMessage(err instanceof Error ? err.message : "Prediction failed");
    } finally {
      setRunning(false);
    }
  }

  const predictedCount = Object.keys(fleet.predictions).length;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold tracking-tight">Predictive maintenance</h2>
          <p className="text-sm text-muted-foreground">
            Trained models estimate wear, failure risk, remaining life and the next hour of
            temperature and vibration for every machine, from its stored readings.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <ConnectionPill state={fleet.connection} />
          {can("platform.control") && (
          <Button size="sm" onClick={runNow} disabled={running || !model?.available}>
            {running ? (
              <Loader2 className="size-4 animate-spin" aria-hidden />
            ) : (
              <Play className="size-4" aria-hidden />
            )}
            Predict now
          </Button>
          )}
        </div>
      </div>
      {runMessage && <p className="text-sm text-muted-foreground">{runMessage}</p>}
      {fleet.error && <p className="text-sm text-destructive">{fleet.error}</p>}

      <Card>
        <CardHeader>
          <CardTitle>Fleet risk</CardTitle>
          <CardDescription>
            {predictedCount
              ? `Latest prediction per machine, highest risk first. Updates live (every minute by default).`
              : model?.available === false
                ? "No trained model is loaded, so there are no predictions."
                : "No predictions yet — each machine needs at least 30 minutes of recent readings."}
          </CardDescription>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-sm">
            <thead>
              <tr className="border-b border-border text-left text-xs text-muted-foreground">
                <th className="py-2 pr-3 font-medium">Machine</th>
                <th className="py-2 pr-3 font-medium">State</th>
                <th className="py-2 pr-3 font-medium" title="Model risk score 0–1, not a calibrated probability">
                  Failure risk (24 h score)
                </th>
                <th className="py-2 pr-3 text-right font-medium">Degradation</th>
                <th className="py-2 pr-3 text-right font-medium">Remaining life</th>
                <th className="py-2 pr-3 text-right font-medium">Temp +60 min</th>
                <th className="py-2 pr-3 text-right font-medium">Vib. +60 min</th>
                <th className="py-2 font-medium">Confidence</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((m) => {
                const p = fleet.predictions[m.id];
                const isActive = m.id === active;
                return (
                  <tr
                    key={m.id}
                    className={`cursor-pointer border-b border-border/60 hover:bg-muted/40 ${isActive ? "bg-accent/10" : ""}`}
                    onClick={() => setSelected(m.id)}
                    aria-selected={isActive}
                  >
                    <td className="py-2 pr-3">
                      <button
                        type="button"
                        className="text-left"
                        onClick={() => setSelected(m.id)}
                      >
                        <span className="font-mono text-xs">{m.machine_id}</span>
                        <span className="block text-xs text-muted-foreground">{m.name}</span>
                      </button>
                    </td>
                    <td className="py-2 pr-3">
                      <StateBadge state={m.state} />
                    </td>
                    <td className="py-2 pr-3">
                      {p ? (
                        <RiskBadge level={p.failure_risk_level} score={p.failure_risk} />
                      ) : (
                        <span className="text-xs text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className="py-2 pr-3 text-right font-mono tabular-nums">
                      {p ? formatPercent(p.degradation) : "—"}
                    </td>
                    <td className="py-2 pr-3 text-right font-mono tabular-nums">
                      {p ? formatRul(p) : "—"}
                    </td>
                    <td className="py-2 pr-3 text-right font-mono tabular-nums">
                      {p?.temperature_forecast.at(-1)
                        ? `${p.temperature_forecast.at(-1)!.value.toFixed(1)} °C`
                        : "—"}
                    </td>
                    <td className="py-2 pr-3 text-right font-mono tabular-nums">
                      {p?.vibration_forecast.at(-1)
                        ? `${p.vibration_forecast.at(-1)!.value.toFixed(2)} mm/s`
                        : "—"}
                    </td>
                    <td className="py-2 text-xs">{p ? p.confidence : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </CardContent>
      </Card>

      {activeMachine && (
        <Card>
          <CardHeader>
            <CardTitle>
              {activeMachine.machine_id} · {activeMachine.name}
            </CardTitle>
            <CardDescription>
              Measured readings (last {HISTORY_MINUTES} min) and the model&apos;s forecast.{" "}
              <Link className="text-accent underline-offset-2 hover:underline" href={`/machines/${activeMachine.id}`}>
                Open machine page
              </Link>
            </CardDescription>
          </CardHeader>
          <CardContent>
            <MachineInsight
              machineId={activeMachine.id}
              predictionId={fleet.predictions[activeMachine.id]?.id}
              series={combined}
            />
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Model performance</CardTitle>
          <CardDescription>
            Random Forest, XGBoost and Gradient Boosting compared with simple baselines on
            held-out machine lives.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {modelError ? (
            <p className="text-sm text-destructive">{modelError}</p>
          ) : model ? (
            <ModelPerformance info={model} />
          ) : (
            <p className="text-sm text-muted-foreground">Loading…</p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
