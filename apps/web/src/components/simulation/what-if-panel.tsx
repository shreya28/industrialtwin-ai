"use client";

import { Play } from "lucide-react";
import { useState } from "react";

import {
  ErrorNote,
  inputClass,
  MinuteChart,
  Panel,
  PrimaryButton,
  SimTag,
  Slider,
} from "@/components/simulation/shared";
import {
  api,
  type MachineParameters,
  type OperatingPoint,
  TWIN_SCENARIOS,
  type TwinScenario,
  type WhatIfResult,
} from "@/lib/api";
import { RISK_LABEL } from "@/lib/predictions";
import {
  BASELINE_COLOR,
  changeTone,
  defaultPoint,
  describePoint,
  formatDelta,
  MODIFIED_COLOR,
  pairSeries,
  SERIES_METRICS,
} from "@/lib/simulation";
import { cn } from "@/lib/utils";

const SCENARIO_LABEL: Record<TwinScenario, string> = {
  degradation: "Gradual degradation",
  bearing_wear: "Bearing wear",
  overheating: "Overheating (cooling loss)",
  pressure_drop: "Pressure drop",
  power_surge: "Power surge",
};
const HORIZONS = [60, 120, 240, 480];

const OUTCOMES: {
  key: string;
  label: string;
  unit: string;
  lowerIsBetter: boolean;
  digits?: number;
}[] = [
  { key: "mean_power_kw", label: "Mean power", unit: "kW", lowerIsBetter: true },
  { key: "energy_kwh", label: "Energy", unit: "kWh", lowerIsBetter: true },
  { key: "energy_per_output_kwh", label: "Energy per output", unit: "kWh", lowerIsBetter: true, digits: 3 },
  { key: "output_pct", label: "Output", unit: "% rated", lowerIsBetter: false, digits: 1 },
  { key: "temperature_c_mean", label: "Temperature (mean)", unit: "°C", lowerIsBetter: true, digits: 1 },
  { key: "vibration_mm_s_mean", label: "Vibration (mean)", unit: "mm/s", lowerIsBetter: true, digits: 3 },
  { key: "health_stress", label: "Health stress index", unit: "", lowerIsBetter: true, digits: 3 },
  { key: "alarm_proximity", label: "Alarm proximity", unit: "", lowerIsBetter: true, digits: 3 },
];

const TONE_CLASS = {
  better: "text-[#4cc38a]",
  worse: "text-[#f08a8a]",
  neutral: "text-muted-foreground",
} as const;

export function WhatIfPanel({
  params,
  onSaved,
}: {
  params: MachineParameters;
  onSaved: () => void;
}) {
  const start = defaultPoint(params);
  const [point, setPoint] = useState<OperatingPoint>(start);
  const [ambientOn, setAmbientOn] = useState(false);
  const [scenario, setScenario] = useState<TwinScenario | "">("");
  const [intensity, setIntensity] = useState(1);
  const [appliesTo, setAppliesTo] = useState<"modified" | "both">("modified");
  const [horizon, setHorizon] = useState(120);
  const [saveName, setSaveName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<WhatIfResult | null>(null);

  const c = params.controls;
  const vfd = params.speed_control === "vfd";
  const ambientDefault = Number(params.nameplate.ambient_c ?? 30);

  async function run(save: boolean) {
    setBusy(true);
    setError(null);
    try {
      const res = await api.simulations.whatIf({
        machine_id: params.machine_id,
        // The point shown when the lab loaded, so the comparison matches what was on screen
        // (live readings move between loading and pressing Simulate).
        baseline: params.context.current,
        modified: { ...point, ambient_c: ambientOn ? (point.ambient_c ?? ambientDefault) : null },
        horizon_min: horizon,
        condition: scenario
          ? { scenario, intensity, start_min: 0, applies_to: appliesTo }
          : null,
        save,
        name: save ? saveName.trim() || null : null,
      });
      setResult(res);
      if (save) onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Simulation failed");
    } finally {
      setBusy(false);
    }
  }

  const r = result?.result;
  return (
    <div className="grid gap-4 xl:grid-cols-[320px_1fr]">
      <Panel
        title="Scenario"
        description={`Starts from the current operating point (${params.context.current_source}): ${describePoint(params.context.current, vfd)}.`}
      >
        <div className="space-y-4">
          <Slider
            id="wi-load"
            label="Load"
            unit="%"
            min={c.load_pct.min}
            max={c.load_pct.max}
            step={0.5}
            value={point.load_pct}
            onChange={(v) =>
              setPoint((p) => ({
                ...p,
                load_pct: v,
              }))
            }
          />
          {c.speed_pct ? (
            <Slider
              id="wi-speed"
              label="VFD speed"
              unit="% rated"
              min={c.speed_pct.min}
              max={c.speed_pct.max}
              value={point.speed_pct ?? c.speed_pct.max}
              onChange={(v) => setPoint((p) => ({ ...p, speed_pct: v }))}
              hint={
                params.nameplate.affinity_load
                  ? "Centrifugal load on a VFD: flow and power follow speed (affinity laws)."
                  : undefined
              }
            />
          ) : (
            <p className="text-[11px] text-muted-foreground">
              Fixed-speed drive: speed cannot be set.
            </p>
          )}
          <div className="space-y-2">
            <label className="flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={ambientOn}
                onChange={(e) => setAmbientOn(e.target.checked)}
              />
              Change cooling-air temperature
            </label>
            {ambientOn && (
              <Slider
                id="wi-ambient"
                label="Ambient"
                unit="°C"
                min={c.ambient_c.min}
                max={c.ambient_c.max}
                value={point.ambient_c ?? ambientDefault}
                onChange={(v) => setPoint((p) => ({ ...p, ambient_c: v }))}
              />
            )}
          </div>

          <div className="space-y-2 border-t border-border pt-3">
            <label htmlFor="wi-scenario" className="text-xs font-medium">
              Abnormal condition
            </label>
            <select
              id="wi-scenario"
              className={inputClass}
              value={scenario}
              onChange={(e) => setScenario(e.target.value as TwinScenario | "")}
            >
              <option value="">None</option>
              {TWIN_SCENARIOS.filter((s) => c.scenarios.includes(s)).map((s) => (
                <option key={s} value={s}>
                  {SCENARIO_LABEL[s]}
                </option>
              ))}
            </select>
            {scenario && (
              <>
                <Slider
                  id="wi-intensity"
                  label="Intensity"
                  unit="×"
                  min={0.5}
                  max={3}
                  step={0.5}
                  value={intensity}
                  onChange={setIntensity}
                />
                <div className="flex gap-3 text-xs" role="radiogroup" aria-label="Apply condition to">
                  {(["modified", "both"] as const).map((v) => (
                    <label key={v} className="flex items-center gap-1.5">
                      <input
                        type="radio"
                        name="applies"
                        checked={appliesTo === v}
                        onChange={() => setAppliesTo(v)}
                      />
                      {v === "modified" ? "Modified run only" : "Both runs"}
                    </label>
                  ))}
                </div>
              </>
            )}
          </div>

          <div className="space-y-1">
            <label htmlFor="wi-horizon" className="text-xs font-medium">
              Horizon
            </label>
            <select
              id="wi-horizon"
              className={inputClass}
              value={horizon}
              onChange={(e) => setHorizon(Number(e.target.value))}
            >
              {HORIZONS.map((h) => (
                <option key={h} value={h}>
                  {h / 60} h
                </option>
              ))}
            </select>
          </div>
          <p className="text-[11px] text-muted-foreground">
            Start health {Math.round(params.context.start_health * 100)} % (
            {params.context.health_source}).
          </p>

          <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
            <PrimaryButton onClick={() => run(false)} disabled={busy}>
              <Play className="size-3.5" aria-hidden /> {busy ? "Simulating…" : "Simulate"}
            </PrimaryButton>
            <button
              type="button"
              onClick={() => {
                setPoint(start);
                setAmbientOn(false);
                setScenario("");
              }}
              className="rounded-md border border-border px-3 py-1.5 text-xs hover:bg-secondary"
            >
              Reset
            </button>
          </div>
          <div className="flex gap-2">
            <input
              aria-label="Name for the saved run"
              placeholder="Name (optional)"
              className={inputClass}
              value={saveName}
              maxLength={120}
              onChange={(e) => setSaveName(e.target.value)}
            />
            <button
              type="button"
              disabled={busy}
              onClick={() => run(true)}
              className="shrink-0 rounded-md border border-border px-3 py-1.5 text-xs hover:bg-secondary disabled:opacity-50"
            >
              Simulate &amp; save
            </button>
          </div>
          {error && <ErrorNote message={error} />}
        </div>
      </Panel>

      <div className="min-w-0 space-y-4">
        {!r ? (
          <div className="grid min-h-48 place-items-center rounded-lg border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
            Change the operating parameters and press Simulate to compare the current point
            with the modified one.
          </div>
        ) : (
          <>
            <Panel
              title="Predicted outcome"
              description={`Current: ${describePoint(r.baseline.point, vfd)} · Modified: ${describePoint(r.modified.point, vfd)} · ${result.horizon_min / 60} h${r.condition ? ` · ${SCENARIO_LABEL[r.condition.scenario]} ×${r.condition.intensity} (${r.condition.applies_to === "both" ? "both runs" : "modified run"})` : ""}`}
              action={<SimTag />}
            >
              <div className="overflow-x-auto">
                <table className="w-full min-w-[480px] text-left text-xs">
                  <caption className="sr-only">Current versus modified operating point</caption>
                  <thead className="text-muted-foreground">
                    <tr>
                      <th className="py-1 font-medium">Outcome</th>
                      <th className="py-1 text-right font-medium">Current</th>
                      <th className="py-1 text-right font-medium">Modified</th>
                      <th className="py-1 text-right font-medium">Change</th>
                    </tr>
                  </thead>
                  <tbody className="font-mono tabular-nums">
                    {OUTCOMES.map((o) => {
                      const d = r.comparison[o.key];
                      if (!d) return null;
                      const tone = changeTone(d, o.lowerIsBetter);
                      const n = (v: number | null) =>
                        v === null ? "—" : v.toFixed(o.digits ?? 2);
                      return (
                        <tr key={o.key} className="border-t border-border/60">
                          <td className="py-1.5 font-sans">
                            {o.label}{" "}
                            {o.unit && (
                              <span className="text-[10px] text-muted-foreground">({o.unit})</span>
                            )}
                          </td>
                          <td className="py-1.5 text-right">{n(d.baseline)}</td>
                          <td className="py-1.5 text-right">{n(d.modified)}</td>
                          <td className={cn("py-1.5 text-right", TONE_CLASS[tone])}>
                            {formatDelta(d, "", o.digits ?? 2)}
                            <span className="sr-only"> ({tone})</span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <p className="mt-2 text-[11px] text-muted-foreground">
                Health stress: 1.0 = healthy machine at rated load (thermal ageing by the 10 °C
                rule and vibration energy); it ranks operating points, it is not a life
                prediction. Green/red mark a simulated improvement/worsening; changes under
                0.5 % are shown as neutral.
              </p>
              {r.modified.summary.limits &&
                Object.entries(r.modified.summary.limits.sensors).some(
                  ([, s]) => s.minutes_beyond_warning > 0,
                ) && (
                  <p className="mt-2 text-xs text-[#fab219]">
                    Modified run exceeds a warning limit:{" "}
                    {Object.entries(r.modified.summary.limits.sensors)
                      .filter(([, s]) => s.minutes_beyond_warning > 0)
                      .map(([k, s]) => `${k} ${s.minutes_beyond_warning} min`)
                      .join(", ")}
                  </p>
                )}
              {r.model_outlook && (
                <div className="mt-3 grid gap-2 sm:grid-cols-2">
                  {(["baseline", "modified"] as const).map((k) => {
                    const o = r.model_outlook![k];
                    return (
                      <div key={k} className="rounded-md border border-border bg-background/40 px-3 py-2 text-xs">
                        <p className="text-[11px] uppercase tracking-wide text-muted-foreground">
                          Failure-risk model · {k === "baseline" ? "current" : "modified"}
                        </p>
                        {o.available ? (
                          <p className="font-mono">
                            {RISK_LABEL[o.failure_risk_level]} · score {o.failure_risk.toFixed(2)}
                          </p>
                        ) : (
                          <p className="text-muted-foreground">{o.reason}</p>
                        )}
                      </div>
                    );
                  })}
                  <p className="text-[10px] text-muted-foreground sm:col-span-2">
                    {r.model_outlook.note}
                  </p>
                </div>
              )}
              {result.run_id && (
                <p className="mt-2 text-[11px] text-accent">Saved to Saved runs.</p>
              )}
            </Panel>

            <section aria-label="Simulated trends" className="grid gap-3 sm:grid-cols-2 2xl:grid-cols-3">
              {SERIES_METRICS.map((m) => (
                <MinuteChart
                  key={m.key}
                  title={m.label}
                  unit={m.unit}
                  rows={pairSeries(r.baseline.series, r.modified.series, m.key)}
                  lines={[
                    { key: "baseline", label: "Current", color: BASELINE_COLOR },
                    { key: "modified", label: "Modified", color: MODIFIED_COLOR, dash: "5 4" },
                  ]}
                />
              ))}
            </section>
            <p className="text-[11px] text-muted-foreground">{result.note}</p>
          </>
        )}
      </div>
    </div>
  );
}
