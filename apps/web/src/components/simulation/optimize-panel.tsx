"use client";

import { Target } from "lucide-react";
import { useState } from "react";
import {
  CartesianGrid,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { RecommendationCard } from "@/components/simulation/recommendation-card";
import {
  ErrorNote,
  inputClass,
  Panel,
  PrimaryButton,
  SimTag,
  Slider,
} from "@/components/simulation/shared";
import { api, type MachineParameters, type OptimizeResult, type Weights } from "@/lib/api";
import {
  BASELINE_COLOR,
  describePoint,
  MODIFIED_COLOR,
  type ParetoPoint,
  paretoPoints,
} from "@/lib/simulation";

const PARETO_COLOR = "#7f8aa3"; // recessive grey: context, not a series identity

const WEIGHTS: { key: keyof Weights; label: string; hint: string }[] = [
  { key: "energy", label: "Energy", hint: "mean electrical power" },
  { key: "health", label: "Machine health", hint: "health stress index" },
  { key: "efficiency", label: "Operational efficiency", hint: "energy per unit of output" },
  { key: "risk", label: "Downtime risk", hint: "alarm-limit proximity (or the failure-risk model, below)" },
];

const OBJECTIVE_COLUMNS = [
  { key: "energy_kw", label: "Power (kW)", digits: 2 },
  { key: "health_stress", label: "Stress", digits: 3 },
  { key: "energy_per_output", label: "kWh/output", digits: 3 },
  { key: "downtime_risk", label: "Risk", digits: 3 },
] as const;

function ParetoTooltip({ active, payload }: { active?: boolean; payload?: { payload?: ParetoPoint }[] }) {
  const p = payload?.[0]?.payload;
  if (!active || !p) return null;
  const label = p.kind === "current" ? "Current point" : p.kind === "chosen" ? "Recommended" : "Pareto point";
  return (
    <div className="space-y-0.5 rounded-md border border-border bg-popover px-2.5 py-1.5 text-xs shadow-lg">
      <p className="font-medium">{label}</p>
      <p className="text-muted-foreground">{describePoint(p.c.point, false)}</p>
      <p className="font-mono">
        {p.x.toFixed(2)} kW · stress {p.y.toFixed(3)} · output {p.c.output_pct.toFixed(1)} %
      </p>
    </div>
  );
}

export function OptimizePanel({
  params,
  onSaved,
}: {
  params: MachineParameters;
  onSaved: () => void;
}) {
  const [demand, setDemand] = useState<number>(Math.round(params.current_output_pct * 10) / 10);
  const [weights, setWeights] = useState<Weights>({ energy: 1, health: 1, efficiency: 1, risk: 1 });
  const [useModel, setUseModel] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<OptimizeResult | null>(null);

  async function run(save: boolean) {
    setBusy(true);
    setError(null);
    try {
      setResult(
        await api.simulations.optimize({
          machine_id: params.machine_id,
          demand_pct: demand,
          current: params.context.current,
          weights,
          use_model: useModel,
          save,
        }),
      );
      if (save) onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Optimisation failed");
    } finally {
      setBusy(false);
    }
  }

  const res = result?.result;
  const points = res && res.status === "ok" ? paretoPoints(res.pareto, res.baseline, res.best) : [];
  const groups = {
    pareto: points.filter((p) => p.kind === "pareto"),
    current: points.filter((p) => p.kind === "current"),
    chosen: points.filter((p) => p.kind === "chosen"),
  };

  return (
    <div className="grid gap-4 xl:grid-cols-[320px_1fr]">
      <Panel
        title="Objectives"
        description="Weights for the four objectives (all minimised). Every candidate must meet the demand and stay inside every warning limit."
      >
        <div className="space-y-4">
          <div className="space-y-1">
            <label htmlFor="opt-demand" className="text-xs font-medium">
              Required output (% of rated)
            </label>
            <input
              id="opt-demand"
              type="number"
              min={1}
              max={100}
              step={0.5}
              className={inputClass}
              value={demand}
              onChange={(e) => setDemand(Number(e.target.value))}
            />
            <p className="text-[10px] text-muted-foreground">
              Default: what the current point delivers ({params.current_output_pct.toFixed(1)} %).
            </p>
          </div>
          {WEIGHTS.map((w) => (
            <Slider
              key={w.key}
              id={`opt-${w.key}`}
              label={w.label}
              unit="×"
              min={0}
              max={5}
              step={0.5}
              value={weights[w.key]}
              onChange={(v) => setWeights((prev) => ({ ...prev, [w.key]: v }))}
              hint={w.hint}
            />
          ))}
          <label className="flex items-center gap-2 text-xs">
            <input type="checkbox" checked={useModel} onChange={(e) => setUseModel(e.target.checked)} />
            Score downtime risk with the failure-risk model (experimental: its scores on twin
            runs are volatile; ignored where its inputs leave the training range)
            {!params.model_available && (
              <span className="text-muted-foreground">(none loaded)</span>
            )}
          </label>
          <div className="flex flex-wrap gap-2 border-t border-border pt-3">
            <PrimaryButton onClick={() => run(false)} disabled={busy || !(demand > 0 && demand <= 100)}>
              <Target className="size-3.5" aria-hidden /> {busy ? "Optimising…" : "Optimise"}
            </PrimaryButton>
            <button
              type="button"
              disabled={busy}
              onClick={() => run(true)}
              className="rounded-md border border-border px-3 py-1.5 text-xs hover:bg-secondary disabled:opacity-50"
            >
              Optimise &amp; save
            </button>
          </div>
          {error && <ErrorNote message={error} />}
        </div>
      </Panel>

      <div className="min-w-0 space-y-4">
        {!result || !res ? (
          <div className="grid min-h-48 place-items-center rounded-lg border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
            The optimiser simulates every operating point the twin allows for this machine,
            keeps the safe ones that meet the demand, and recommends the best trade-off.
          </div>
        ) : (
          <>
            {result.recommendations.map((rec, i) => (
              <RecommendationCard key={i} rec={rec} />
            ))}
            {res.status === "ok" && (
              <>
                <Panel
                  title="Trade-off: power vs health stress"
                  description={`${res.evaluated} operating points simulated, ${res.feasible} feasible, ${res.pareto.length} on the Pareto front (no other feasible point is better on every objective). Downtime risk from ${res.risk_source}. Weighted gain ${res.weighted_gain_pct.toFixed(1)} %.`}
                  action={<SimTag />}
                >
                  <div className="mb-1 flex flex-wrap gap-4 text-[11px] text-muted-foreground">
                    <span className="inline-flex items-center gap-1.5">
                      <svg width="10" height="10" aria-hidden><circle cx="5" cy="5" r="4" fill={PARETO_COLOR} /></svg>
                      Pareto point
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                      <svg width="10" height="10" aria-hidden><rect x="1" y="1" width="8" height="8" fill={BASELINE_COLOR} /></svg>
                      Current
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                      <svg width="12" height="12" aria-hidden><path d="M6 1 L11 11 L1 11 Z" fill={MODIFIED_COLOR} /></svg>
                      Recommended
                    </span>
                  </div>
                  <div className="h-64">
                    <ResponsiveContainer width="100%" height="100%">
                      <ScatterChart margin={{ top: 8, right: 12, bottom: 18, left: 4 }}>
                        <CartesianGrid stroke="var(--border)" />
                        <XAxis
                          type="number"
                          dataKey="x"
                          name="Power"
                          domain={["auto", "auto"]}
                          tick={{ fill: "var(--muted-foreground)", fontSize: 10 }}
                          tickFormatter={(v: number) => v.toFixed(1)}
                          label={{ value: "Mean power (kW)", position: "insideBottom", offset: -10, fill: "var(--muted-foreground)", fontSize: 10 }}
                        />
                        <YAxis
                          type="number"
                          dataKey="y"
                          name="Stress"
                          width={48}
                          domain={["auto", "auto"]}
                          tick={{ fill: "var(--muted-foreground)", fontSize: 10 }}
                          tickFormatter={(v: number) => v.toFixed(2)}
                        />
                        <Tooltip content={<ParetoTooltip />} isAnimationActive={false} />
                        <Scatter data={groups.pareto} fill={PARETO_COLOR} isAnimationActive={false} />
                        <Scatter data={groups.current} fill={BASELINE_COLOR} shape="square" isAnimationActive={false} />
                        <Scatter data={groups.chosen} fill={MODIFIED_COLOR} shape="triangle" isAnimationActive={false} />
                      </ScatterChart>
                    </ResponsiveContainer>
                  </div>
                  <p className="text-[10px] text-muted-foreground">Y axis: health stress index (1.0 = rated load).</p>
                </Panel>

                <Panel title="Shortlist" description="Leading Pareto points (by weighted score; lower is better) and the current point.">
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[560px] text-left text-xs">
                      <thead className="text-muted-foreground">
                        <tr>
                          <th className="py-1 font-medium">Operating point</th>
                          <th className="py-1 text-right font-medium">Output %</th>
                          {OBJECTIVE_COLUMNS.map((c) => (
                            <th key={c.key} className="py-1 text-right font-medium">{c.label}</th>
                          ))}
                          <th className="py-1 text-right font-medium">Score</th>
                        </tr>
                      </thead>
                      <tbody className="font-mono tabular-nums">
                        {[res.baseline, ...res.finalists].map((c, i) => (
                          <tr key={i} className="border-t border-border/60">
                            <td className="py-1.5 font-sans">
                              {i === 0 ? <span className="mr-1 text-muted-foreground">Current ·</span> : null}
                              {describePoint(c.point, params.speed_control === "vfd")}
                            </td>
                            <td className="py-1.5 text-right">{c.output_pct.toFixed(1)}</td>
                            {OBJECTIVE_COLUMNS.map((col) => (
                              <td key={col.key} className="py-1.5 text-right">
                                {c.objectives[col.key].toFixed(col.digits)}
                              </td>
                            ))}
                            <td className="py-1.5 text-right">{c.score === null ? "—" : c.score.toFixed(3)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </Panel>
              </>
            )}
            {result.run_id && <p className="text-[11px] text-accent">Saved to Saved runs.</p>}
          </>
        )}
      </div>
    </div>
  );
}
