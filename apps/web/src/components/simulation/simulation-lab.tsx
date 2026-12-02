"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { RequirePermission } from "@/components/auth/access";
import { OptimizePanel } from "@/components/simulation/optimize-panel";
import { RlPanel } from "@/components/simulation/rl-panel";
import { SavedRuns } from "@/components/simulation/saved-runs";
import { ErrorNote, inputClass, SimulatedBanner } from "@/components/simulation/shared";
import { WhatIfPanel } from "@/components/simulation/what-if-panel";
import { api, type MachineParameters, type MachineSummary } from "@/lib/api";
import { cn } from "@/lib/utils";

const TABS = [
  { key: "what-if", label: "What-if" },
  { key: "optimize", label: "Optimisation" },
  { key: "rl", label: "RL control" },
  { key: "runs", label: "Saved runs" },
] as const;
type Tab = (typeof TABS)[number]["key"];

function isTab(v: string | null): v is Tab {
  return TABS.some((t) => t.key === v);
}

/** Industrial Simulation Lab: what-if, optimisation, RL control and saved runs. */
export function SimulationLab() {
  const router = useRouter();
  const search = useSearchParams();
  const [machines, setMachines] = useState<MachineSummary[] | null>(null);
  // Loaded state is tagged with the machine it belongs to, so switching machines shows
  // "loading" without resetting state inside the effect.
  const [loaded, setLoaded] = useState<{ id: string; params: MachineParameters } | null>(null);
  const [failure, setFailure] = useState<{ id: string | null; message: string } | null>(null);
  const [saved, setSaved] = useState(0);

  const machineId = search.get("machine") ?? machines?.[0]?.id ?? null;
  const tabParam = search.get("tab");
  const tab: Tab = isTab(tabParam) ? tabParam : "what-if";

  function navigate(next: { machine?: string; tab?: Tab }) {
    const q = new URLSearchParams(search.toString());
    if (next.machine) q.set("machine", next.machine);
    if (next.tab) q.set("tab", next.tab);
    router.replace(`/simulation?${q}`, { scroll: false });
  }

  useEffect(() => {
    const controller = new AbortController();
    api.machines(controller.signal).then(
      (page) =>
        setMachines([...page.items].sort((a, b) => a.machine_id.localeCompare(b.machine_id))),
      (err: unknown) => {
        if (!controller.signal.aborted)
          setFailure({ id: null, message: err instanceof Error ? err.message : "API unreachable" });
      },
    );
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!machineId) return;
    const controller = new AbortController();
    api.simulations.parameters(machineId, controller.signal).then(
      (params) => setLoaded({ id: machineId, params }),
      (err: unknown) => {
        if (!controller.signal.aborted)
          setFailure({ id: machineId, message: err instanceof Error ? err.message : "Unavailable" });
      },
    );
    return () => controller.abort();
  }, [machineId]);

  const params = loaded && loaded.id === machineId ? loaded.params : null;
  const error =
    failure && (failure.id === null || failure.id === machineId) && !params ? failure.message : null;

  return (
    <div className="space-y-4">
      <SimulatedBanner />
      <div className="flex flex-wrap items-end gap-4">
        <div className="w-full max-w-xs space-y-1">
          <label htmlFor="lab-machine" className="text-xs font-medium">
            Machine
          </label>
          <select
            id="lab-machine"
            className={inputClass}
            value={machineId ?? ""}
            disabled={!machines}
            onChange={(e) => navigate({ machine: e.target.value })}
          >
            {(machines ?? []).map((m) => (
              <option key={m.id} value={m.id}>
                {m.machine_id} — {m.name}
              </option>
            ))}
          </select>
        </div>
        {params && (
          <dl className="flex flex-wrap gap-x-5 gap-y-1 text-xs">
            <div>
              <dt className="text-muted-foreground">Type</dt>
              <dd className="capitalize">
                {params.machine_type} · {params.speed_control === "vfd" ? "VFD" : "fixed speed"}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Rated</dt>
              <dd className="font-mono">
                {String(params.nameplate.rated_power_kw)} kW · {String(params.nameplate.rated_rpm)} rpm
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Current output</dt>
              <dd className="font-mono">{params.current_output_pct.toFixed(1)} % rated</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Start health</dt>
              <dd className="font-mono">
                {Math.round(params.context.start_health * 100)} %{" "}
                <span className="font-sans text-muted-foreground">({params.context.health_source})</span>
              </dd>
            </div>
          </dl>
        )}
      </div>

      <div role="tablist" aria-label="Simulation lab" className="flex flex-wrap gap-1 border-b border-border">
        {TABS.map((t) => (
          <button
            key={t.key}
            role="tab"
            type="button"
            aria-selected={tab === t.key}
            onClick={() => navigate({ tab: t.key })}
            className={cn(
              "-mb-px border-b-2 px-3 py-2 text-xs font-medium",
              tab === t.key
                ? "border-accent text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {t.label}
          </button>
        ))}
      </div>

      {error && <ErrorNote message={error} />}
      {!params && !error && <p className="text-sm text-muted-foreground">Loading machine…</p>}
      {params && (
        <div role="tabpanel">
          {/* Keyed by machine so controls reset to the new machine's operating point. */}
          {tab === "what-if" && (
            <RequirePermission permission="simulations.run">
              <WhatIfPanel key={params.machine_id} params={params} onSaved={() => setSaved((n) => n + 1)} />
            </RequirePermission>
          )}
          {tab === "optimize" && (
            <RequirePermission permission="simulations.run">
              <OptimizePanel key={params.machine_id} params={params} onSaved={() => setSaved((n) => n + 1)} />
            </RequirePermission>
          )}
          {tab === "rl" && (
            <RequirePermission permission="simulations.run">
              <RlPanel key={params.machine_id} params={params} />
            </RequirePermission>
          )}
          {tab === "runs" && <SavedRuns machineId={params.machine_id} refresh={saved} />}
        </div>
      )}
    </div>
  );
}
