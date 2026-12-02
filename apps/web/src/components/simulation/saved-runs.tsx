"use client";

import { Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { ErrorNote, Panel, SimTag } from "@/components/simulation/shared";
import { api, type Delta, type SimulationRunSummary } from "@/lib/api";
import { formatDelta } from "@/lib/simulation";

const timeFmt = new Intl.DateTimeFormat(undefined, { dateStyle: "short", timeStyle: "short" });
const MAX_COMPARE = 3;

const WHAT_IF_ROWS: { key: string; label: string; unit: string }[] = [
  { key: "energy_kwh", label: "Energy", unit: "kWh" },
  { key: "temperature_c_mean", label: "Temperature", unit: "°C" },
  { key: "vibration_mm_s_mean", label: "Vibration", unit: "mm/s" },
  { key: "health_stress", label: "Health stress", unit: "" },
  { key: "output_pct", label: "Output", unit: "%" },
];

function point(p: unknown): string {
  if (!p || typeof p !== "object") return "—";
  const q = p as { load_pct?: number; speed_pct?: number | null };
  return `load ${q.load_pct?.toFixed(0)} %${q.speed_pct != null ? `, speed ${q.speed_pct.toFixed(0)} %` : ""}`;
}

/** Saved simulation runs of one machine; select up to three to compare side by side. */
export function SavedRuns({ machineId, refresh }: { machineId: string; refresh: number }) {
  const [runs, setRuns] = useState<SimulationRunSummary[] | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api.simulations.runs(machineId, controller.signal).then(
      (r) => {
        setRuns(r);
        setSelected((s) => s.filter((id) => r.some((x) => x.id === id)));
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Unavailable");
      },
    );
    return () => controller.abort();
  }, [machineId, refresh, reload]);

  async function remove(id: string) {
    if (!window.confirm("Delete this saved simulation run? This cannot be undone.")) return;
    try {
      await api.simulations.deleteRun(id);
      setReload((n) => n + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed");
    }
  }

  const compared = (runs ?? []).filter((r) => selected.includes(r.id));
  const whatIfs = compared.filter((r) => r.kind === "what_if");
  const opts = compared.filter((r) => r.kind === "optimization");

  return (
    <div className="space-y-4">
      <Panel
        title="Saved runs"
        description={`Select up to ${MAX_COMPARE} runs to compare. Saved runs are simulations; deleting one removes only the saved simulation.`}
        action={<SimTag />}
      >
        {error && <ErrorNote message={error} />}
        {runs === null ? (
          <p className="text-xs text-muted-foreground">Loading…</p>
        ) : runs.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            No saved runs for this machine yet. Use “Simulate &amp; save” or “Optimise &amp; save”.
          </p>
        ) : (
          <ul className="divide-y divide-border/60 text-xs">
            {runs.map((r) => (
              <li key={r.id} className="flex items-center gap-3 py-2">
                <input
                  type="checkbox"
                  aria-label={`Compare ${r.name}`}
                  checked={selected.includes(r.id)}
                  disabled={!selected.includes(r.id) && selected.length >= MAX_COMPARE}
                  onChange={(e) =>
                    setSelected((s) => (e.target.checked ? [...s, r.id] : s.filter((x) => x !== r.id)))
                  }
                />
                <div className="min-w-0 flex-1">
                  <p className="truncate font-medium">{r.name}</p>
                  <p className="text-[11px] text-muted-foreground">
                    {r.kind === "what_if" ? "What-if" : "Optimisation"} ·{" "}
                    {timeFmt.format(new Date(r.created_at))}
                    {r.model_version ? ` · model ${r.model_version}` : ""}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => remove(r.id)}
                  className="rounded p-1 text-muted-foreground hover:bg-secondary hover:text-foreground"
                  aria-label={`Delete ${r.name}`}
                >
                  <Trash2 className="size-3.5" aria-hidden />
                </button>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      {whatIfs.length > 0 && (
        <Panel title="Compare what-if runs" description="Change from each run's own starting point.">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[420px] text-left text-xs">
              <thead className="text-muted-foreground">
                <tr>
                  <th className="py-1 font-medium">Outcome</th>
                  {whatIfs.map((r) => (
                    <th key={r.id} className="py-1 text-right font-medium">{r.name}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="font-mono tabular-nums">
                {WHAT_IF_ROWS.map((row) => (
                  <tr key={row.key} className="border-t border-border/60">
                    <td className="py-1.5 font-sans">{row.label}</td>
                    {whatIfs.map((r) => {
                      const d = r.headline[row.key] as Delta | undefined;
                      return (
                        <td key={r.id} className="py-1.5 text-right">
                          {d ? `${d.modified?.toFixed(2)} (${formatDelta(d, row.unit)})` : "—"}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      )}

      {opts.length > 0 && (
        <Panel title="Compare optimisation runs">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[420px] text-left text-xs">
              <thead className="text-muted-foreground">
                <tr>
                  <th className="py-1 font-medium" />
                  {opts.map((r) => (
                    <th key={r.id} className="py-1 text-right font-medium">{r.name}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="font-mono tabular-nums">
                <tr className="border-t border-border/60">
                  <td className="py-1.5 font-sans">Recommendation</td>
                  {opts.map((r) => (
                    <td key={r.id} className="py-1.5 text-right">
                      {r.headline.status !== "ok" ? "infeasible" : r.headline.recommend_change ? "change" : "keep"}
                    </td>
                  ))}
                </tr>
                <tr className="border-t border-border/60">
                  <td className="py-1.5 font-sans">Recommended point</td>
                  {opts.map((r) => (
                    <td key={r.id} className="py-1.5 text-right">{point(r.headline.best_point)}</td>
                  ))}
                </tr>
                <tr className="border-t border-border/60">
                  <td className="py-1.5 font-sans">Weighted gain</td>
                  {opts.map((r) => (
                    <td key={r.id} className="py-1.5 text-right">
                      {typeof r.headline.weighted_gain_pct === "number"
                        ? `${r.headline.weighted_gain_pct.toFixed(1)} %`
                        : "—"}
                    </td>
                  ))}
                </tr>
              </tbody>
            </table>
          </div>
        </Panel>
      )}
    </div>
  );
}
