"use client";

import { FlaskConical, Play, ShieldOff } from "lucide-react";
import { useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { Assumptions } from "@/components/analytics/shared";
import { ErrorNote, useAction } from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import {
  analyticsApi,
  fmtNum,
  type Objectives,
  type OptimizationMachine,
  type OptimizationReport,
  type Weights,
} from "@/lib/analytics";

const OBJECTIVES: { key: keyof Objectives; label: string; digits: number; unit: string }[] = [
  { key: "energy_kw", label: "Power", digits: 2, unit: " kW" },
  { key: "health_stress", label: "Health stress", digits: 3, unit: "" },
  { key: "energy_per_output", label: "Energy per output", digits: 3, unit: "" },
  { key: "downtime_risk", label: "Downtime risk", digits: 3, unit: "" },
];
const WEIGHT_LABEL: Record<keyof Weights, string> = {
  energy: "Energy",
  health: "Health",
  efficiency: "Efficiency",
  risk: "Downtime risk",
};

function Change({ pct }: { pct: number | null }) {
  if (pct === null) return <span className="text-muted-foreground">—</span>;
  // Every objective is minimised: lower is better.
  const better = pct < 0;
  return (
    <span className={better ? "text-success" : pct > 0 ? "text-warning" : "text-muted-foreground"}>
      {pct > 0 ? "+" : ""}
      {fmtNum(pct, 1, "%")}
    </span>
  );
}

function point(p: Record<string, number> | null): string {
  if (!p) return "—";
  return Object.entries(p)
    .map(([k, v]) => `${k.replace("_pct", " %").replace("_c", " °C").replaceAll("_", " ")} ${fmtNum(v, 0)}`)
    .join(" · ");
}

function MachineRow({ m }: { m: OptimizationMachine }) {
  return (
    <tr className="border-t border-border align-top">
      <td className="px-3 py-2">
        <p className="font-medium">{m.tag}</p>
        <p className="text-[11px] text-muted-foreground">
          {m.machine_type} · {m.site_code}
        </p>
      </td>
      <td className="px-3 py-2">
        {m.status === "ok" ? (
          m.recommend_change ? (
            <span className="text-success">Change suggested</span>
          ) : (
            <span className="text-muted-foreground">Current point is best</span>
          )
        ) : (
          <span className="text-warning" title={m.detail ?? undefined}>
            {m.status === "infeasible" ? "No feasible point" : "Not simulated"}
          </span>
        )}
        {m.detail && <p className="mt-0.5 max-w-48 text-[11px] text-muted-foreground">{m.detail}</p>}
      </td>
      <td className="px-3 py-2 text-[11px] text-muted-foreground">
        <p>Now: {point(m.baseline_point)}</p>
        <p>Optimised: {point(m.optimized_point)}</p>
        <p>Demand: {fmtNum(m.demand_pct, 1, "%")}</p>
      </td>
      {OBJECTIVES.map((o) => (
        <td key={o.key} className="px-3 py-2 text-right font-mono tabular-nums">
          <p>{fmtNum(m.baseline?.[o.key] ?? null, o.digits, o.unit)}</p>
          <p>{fmtNum(m.optimized?.[o.key] ?? null, o.digits, o.unit)}</p>
          <p className="text-[11px]">
            <Change pct={m.change_pct[o.key]} />
          </p>
        </td>
      ))}
      <td className="px-3 py-2 text-right font-mono tabular-nums">
        <p>{fmtNum(m.measured_avg_power_kw, 2, " kW")}</p>
        <p className="text-[11px] text-muted-foreground">{fmtNum(m.measured_coverage_pct, 0, "%")} coverage</p>
      </td>
    </tr>
  );
}

export function OptimizationTab({
  siteId,
  machineIds,
  machineCount,
  start,
  end,
}: {
  siteId?: string;
  machineIds: string[];
  machineCount: number;
  start?: string;
  end?: string;
}) {
  const { can, me } = useAuth();
  const [weights, setWeights] = useState<Weights>({ energy: 1, health: 1, efficiency: 1, risk: 1 });
  const [result, setResult] = useState<OptimizationReport | null>(null);
  const action = useAction();
  const allowed = siteId ? can("simulations.run", siteId) : (me?.sites ?? []).some((s) => can("simulations.run", s.id));
  const scopeOk = machineIds.length > 0 || Boolean(siteId);
  const tooMany = machineCount > 12;

  return (
    <div className="space-y-5">
      <div className="flex gap-2 rounded-lg border border-border bg-card/60 p-3 text-xs">
        <ShieldOff className="mt-0.5 size-4 shrink-0 text-accent" aria-hidden />
        <p className="text-muted-foreground">
          Compares each machine&apos;s current operating point with the best one the digital twin finds for the same demand
          inside every warning limit. <strong className="text-foreground">All optimised figures are simulated.</strong>{" "}
          Measured average power is shown beside them from telemetry. Physical control is disabled: nothing is sent to any
          machine.
        </p>
      </div>

      <section className="rounded-lg border border-border bg-card/60 p-4">
        <h2 className="text-sm font-semibold">Objective weights</h2>
        <p className="mb-3 text-[11px] text-muted-foreground">
          Higher weight = more important. Weights are normalised; all objectives are minimised.
        </p>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {(Object.keys(WEIGHT_LABEL) as (keyof Weights)[]).map((k) => (
            <label key={k} className="text-xs">
              <span className="flex justify-between">
                <span>{WEIGHT_LABEL[k]}</span>
                <span className="font-mono tabular-nums">{weights[k].toFixed(1)}</span>
              </span>
              <input
                type="range"
                min={0}
                max={3}
                step={0.5}
                value={weights[k]}
                onChange={(e) => setWeights((w) => ({ ...w, [k]: Number(e.target.value) }))}
                className="mt-1 w-full accent-[var(--primary)]"
              />
            </label>
          ))}
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <Button
            size="sm"
            disabled={!allowed || !scopeOk || tooMany || action.busy || Object.values(weights).every((v) => v === 0)}
            onClick={async () => {
              const r = await action.run(() =>
                analyticsApi.optimize({ site_id: siteId, machine_ids: machineIds, weights, start, end }),
              );
              if (r) setResult(r);
            }}
          >
            <Play aria-hidden />
            {action.busy ? "Simulating…" : `Simulate ${machineIds.length || machineCount} machine${(machineIds.length || machineCount) === 1 ? "" : "s"}`}
          </Button>
          {!allowed && <span className="text-[11px] text-muted-foreground">Your role cannot run simulations.</span>}
          {allowed && !scopeOk && (
            <span className="text-[11px] text-muted-foreground">Choose a site or a machine first (up to 12 machines).</span>
          )}
          {allowed && tooMany && (
            <span className="text-[11px] text-warning">
              {machineCount} machines selected — narrow by machine type or pick a machine (max 12).
            </span>
          )}
        </div>
        <ErrorNote error={action.error} />
      </section>

      {result && (
        <>
          <section className="rounded-lg border border-border bg-card/60">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
              <h2 className="flex items-center gap-2 text-sm font-semibold">
                <FlaskConical className="size-4 text-muted-foreground" aria-hidden />
                Baseline vs optimised (simulated)
              </h2>
              <p className="text-[11px] text-muted-foreground">
                Simulated power: {fmtNum(result.simulated_totals.baseline_energy_kw, 1, " kW")} now →{" "}
                {fmtNum(result.simulated_totals.optimized_energy_kw, 1, " kW")} optimised ·{" "}
                {result.simulated_totals.machines_recommending_change ?? 0} of{" "}
                {result.simulated_totals.machines_optimized ?? 0} suggest a change · measured average{" "}
                {fmtNum(result.measured_totals.avg_power_kw, 1, " kW")}
              </p>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[1100px] text-left text-xs">
                <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
                  <tr>
                    <th className="px-3 py-2 font-medium">Machine</th>
                    <th className="px-3 py-2 font-medium">Result</th>
                    <th className="px-3 py-2 font-medium">Operating point</th>
                    {OBJECTIVES.map((o) => (
                      <th key={o.key} className="px-3 py-2 text-right font-medium">
                        {o.label}
                        <span className="block font-normal">now / optimised / change</span>
                      </th>
                    ))}
                    <th className="px-3 py-2 text-right font-medium">
                      Measured power
                      <span className="block font-normal">telemetry, selected range</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {result.machines.map((m) => (
                    <MachineRow key={m.machine_id} m={m} />
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <div className="grid gap-3 lg:grid-cols-2">
            <Assumptions title="Constraints" items={result.constraints} />
            <Assumptions title="Assumptions" items={result.assumptions} />
          </div>
        </>
      )}
    </div>
  );
}
