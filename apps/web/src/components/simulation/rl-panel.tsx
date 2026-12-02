"use client";

import { Bot, Shuffle } from "lucide-react";
import { useEffect, useState } from "react";

import {
  ErrorNote,
  type LineSpec,
  MinuteChart,
  Panel,
  PrimaryButton,
  SimTag,
} from "@/components/simulation/shared";
import {
  api,
  ApiError,
  type Controller,
  type EpisodeMetric,
  type EpisodeStep,
  type MachineParameters,
  type RlTrainingReport,
} from "@/lib/api";
import {
  CONTROLLER_COLOR,
  CONTROLLER_DASH,
  CONTROLLER_LABEL,
  episodeRows,
} from "@/lib/simulation";

const CONTROLLERS: Controller[] = ["rl", "demand_following", "nominal"];
const METRICS: { key: EpisodeMetric; label: string; digits: number; lowerIsBetter: boolean }[] = [
  { key: "energy_kwh", label: "Energy (kWh)", digits: 1, lowerIsBetter: true },
  { key: "demand_served_pct", label: "Demand served (%)", digits: 1, lowerIsBetter: false },
  { key: "mean_stress", label: "Health stress (mean)", digits: 3, lowerIsBetter: true },
  { key: "warning_minutes", label: "Minutes beyond warning", digits: 1, lowerIsBetter: true },
  { key: "alarm_minutes", label: "Minutes beyond alarm", digits: 1, lowerIsBetter: true },
  { key: "shield_interventions", label: "Safety-shield interventions", digits: 1, lowerIsBetter: true },
  { key: "reward", label: "Reward (higher is better)", digits: 1, lowerIsBetter: false },
];

function lines(traces: Partial<Record<Controller, EpisodeStep[]>>, withDemand: boolean) {
  const out: LineSpec[] = (Object.keys(traces) as Controller[]).map((c) => ({
    key: c,
    label: CONTROLLER_LABEL[c],
    color: CONTROLLER_COLOR[c],
    dash: CONTROLLER_DASH[c],
  }));
  if (withDemand) out.unshift({ key: "demand", label: "Demand", color: "#9aa4b8", dash: "1 4" });
  return out;
}

type Load =
  | { kind: "loading" }
  | { kind: "missing"; message: string }
  | { kind: "ready"; report: RlTrainingReport };

export function RlPanel({ params }: { params: MachineParameters }) {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [traces, setTraces] = useState<Partial<Record<Controller, EpisodeStep[]>> | null>(null);
  const [episodeTotals, setEpisodeTotals] = useState<Record<Controller, Record<string, number>> | null>(null);
  const [seed, setSeed] = useState(1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    api.simulations.rl(params.machine_id, controller.signal).then(
      (r) => {
        setLoad({ kind: "ready", report: r.report });
        setTraces(r.report.evaluation.example);
        setEpisodeTotals(null);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setLoad({
          kind: "missing",
          message:
            err instanceof ApiError && err.status === 404
              ? "No RL agent has been trained for this machine. Train one with: docker compose --profile ml run --rm rl-trainer"
              : err instanceof Error
                ? err.message
                : "RL report unavailable",
        });
      },
    );
    return () => controller.abort();
  }, [params.machine_id]);

  async function newShift() {
    setBusy(true);
    setError(null);
    try {
      const next = seed + 1;
      const r = await api.simulations.rlEpisode(params.machine_id, 50_000 + next);
      setSeed(next);
      const runs = r.report.runs;
      setTraces(Object.fromEntries(CONTROLLERS.map((c) => [c, runs[c].trace])));
      setEpisodeTotals(
        Object.fromEntries(
          CONTROLLERS.map((c) => [c, Object.fromEntries(METRICS.map((m) => [m.key, runs[c][m.key]]))]),
        ) as Record<Controller, Record<string, number>>,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Simulation failed");
    } finally {
      setBusy(false);
    }
  }

  if (load.kind !== "ready") {
    return (
      <div className="flex items-start gap-2 rounded-lg border border-dashed border-border p-4 text-sm text-muted-foreground">
        <Bot className="mt-0.5 size-4 shrink-0 text-accent" aria-hidden />
        {load.kind === "loading" ? "Loading RL report…" : load.message}
      </div>
    );
  }

  const { report } = load;
  const ev = report.evaluation;
  return (
    <div className="space-y-4">
      <Panel
        title="Reinforcement-learning control vs conventional baselines"
        description={
          <>
            Task: every 5 minutes over an 8-hour shift, set {report.levers.join(" and ")} so a varying
            demand is met with as little energy and stress as possible, never reaching warning limits.
            All three controllers act through the same safety shield (range clamp, rate limit, no
            increase near a warning limit). {report.algorithm}, {report.timesteps.toLocaleString()} training
            steps ({report.train_seconds} s). Evaluated on {ev.episodes} held-out simulated shifts with
            identical demand profiles and noise for every controller.
          </>
        }
        action={<SimTag />}
      >
        <div className="overflow-x-auto">
          <table className="w-full min-w-[620px] text-left text-xs">
            <caption className="sr-only">Mean ± standard deviation over the evaluation shifts</caption>
            <thead className="text-muted-foreground">
              <tr>
                <th className="py-1 font-medium">Per shift (mean ± sd)</th>
                {CONTROLLERS.map((c) => (
                  <th key={c} className="py-1 text-right font-medium">
                    {CONTROLLER_LABEL[c]}
                  </th>
                ))}
                <th className="py-1 text-right font-medium">RL − demand-following (95 % CI)</th>
              </tr>
            </thead>
            <tbody className="font-mono tabular-nums">
              {METRICS.map((m) => {
                const diff = ev.rl_minus_baseline.demand_following[m.key];
                return (
                  <tr key={m.key} className="border-t border-border/60">
                    <td className="py-1.5 font-sans">{m.label}</td>
                    {CONTROLLERS.map((c) => {
                      const s = ev.summary[c][m.key];
                      return (
                        <td key={c} className="py-1.5 text-right">
                          {s.mean.toFixed(m.digits)}
                          <span className="text-muted-foreground"> ± {s.std.toFixed(m.digits)}</span>
                        </td>
                      );
                    })}
                    <td className="py-1.5 text-right">
                      {diff
                        ? `${diff.mean > 0 ? "+" : diff.mean < 0 ? "−" : ""}${Math.abs(diff.mean).toFixed(m.digits)}${diff.ci95 ? ` [${diff.ci95[0].toFixed(m.digits)}, ${diff.ci95[1].toFixed(m.digits)}]` : ""}`
                        : "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="mt-2 text-[11px] text-muted-foreground">
          These are measured results of simulation runs, not field results. Where the 95 %
          interval includes 0 the difference is not distinguishable from noise over these
          shifts. The agent does not win on every machine or every measure; read the table as
          a comparison, not a claim of improvement.
        </p>
      </Panel>

      <Panel
        title={episodeTotals ? `Simulated shift (seed ${50_000 + seed})` : "Example evaluation shift"}
        description="Output against demand and the power each controller draws over one shift."
        action={
          <PrimaryButton onClick={newShift} disabled={busy}>
            <Shuffle className="size-3.5" aria-hidden /> {busy ? "Simulating…" : "Simulate a new shift"}
          </PrimaryButton>
        }
      >
        {error && <ErrorNote message={error} />}
        {traces && (
          <div className="grid gap-3 lg:grid-cols-2">
            <MinuteChart
              title="Output vs demand"
              unit="% rated"
              xLabel="min"
              rows={episodeRows(traces, "output")}
              lines={lines(traces, true)}
              height={220}
            />
            <MinuteChart
              title="Electrical power"
              unit="kW"
              xLabel="min"
              rows={episodeRows(traces, "power_kw")}
              lines={lines(traces, false)}
              height={220}
            />
          </div>
        )}
        {episodeTotals && (
          <table className="mt-3 w-full text-left text-xs">
            <thead className="text-muted-foreground">
              <tr>
                <th className="py-1 font-medium">This shift</th>
                {CONTROLLERS.map((c) => (
                  <th key={c} className="py-1 text-right font-medium">{CONTROLLER_LABEL[c]}</th>
                ))}
              </tr>
            </thead>
            <tbody className="font-mono tabular-nums">
              {METRICS.slice(0, 4).map((m) => (
                <tr key={m.key} className="border-t border-border/60">
                  <td className="py-1 font-sans">{m.label}</td>
                  {CONTROLLERS.map((c) => (
                    <td key={c} className="py-1 text-right">{episodeTotals[c][m.key].toFixed(m.digits)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>
      <p className="text-[11px] text-muted-foreground">{report.note}</p>
    </div>
  );
}
