"use client";

import { Pause, Play, RotateCcw, Zap } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { ConnectionPill } from "@/components/telemetry/connection-pill";
import { Button } from "@/components/ui/button";
import {
  api,
  SCENARIOS,
  type Scenario,
  type SimulatorMachine,
  type SimulatorStatus,
  type SimulatorStatusOut,
} from "@/lib/api";
import { type LiveEvent, useLiveStream } from "@/lib/live";
import { cn } from "@/lib/utils";

export const SCENARIO_INFO: Record<Scenario, { label: string; effect: string }> = {
  overheating: { label: "Gradual overheating", effect: "Cooling fails over ~15 min; temperature climbs" },
  bearing_wear: { label: "Bearing wear", effect: "Vibration rises over ~30 min, with friction heat" },
  pressure_drop: { label: "Sudden pressure drop", effect: "Leak / loss of prime within seconds" },
  power_surge: { label: "Power surge", effect: "Electrical load nearly doubles over ~2 min" },
  comm_failure: { label: "Communication failure", effect: "Machine stops reporting → goes offline" },
  degradation: { label: "Equipment degradation", effect: "Health declines over ~1 h; everything drifts" },
  sensor_disconnect: { label: "Sensor disconnect", effect: "One sensor stops sending values" },
};

const INTERVALS = [0.5, 1, 2, 5];
const TIME_SCALES = [1, 10, 60, 300, 600];

const selectClass =
  "h-8 rounded-md border border-input bg-background px-2 text-xs text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[11px] text-muted-foreground">{label}</dt>
      <dd className="font-mono text-sm tabular-nums">{value}</dd>
    </div>
  );
}

function HealthBar({ health }: { health: number }) {
  const pct = Math.round(health * 100);
  return (
    <div className="flex items-center gap-2" title={`Simulated health ${pct}%`}>
      <div className="h-1.5 w-20 overflow-hidden rounded-full bg-secondary" aria-hidden>
        <div className="h-full rounded-full bg-primary" style={{ width: `${pct}%` }} />
      </div>
      <span className="font-mono text-xs tabular-nums text-muted-foreground">{pct}%</span>
    </div>
  );
}

function MachineRow({
  m,
  busy,
  onToggle,
  onScenario,
  onReset,
}: {
  m: SimulatorMachine;
  busy: boolean;
  onToggle: (enabled: boolean) => void;
  onScenario: (s: Scenario, intensity: number) => void;
  onReset: () => void;
}) {
  const [scenario, setScenario] = useState<Scenario>("overheating");
  const [intensity, setIntensity] = useState(1);
  return (
    <tr className="border-b border-border/60 last:border-0">
      <td className="px-3 py-2">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={m.enabled}
            disabled={busy}
            onChange={(e) => onToggle(e.target.checked)}
            className="size-4 accent-[var(--primary)]"
            aria-label={`Simulate ${m.machine_id}`}
          />
          <span className="whitespace-nowrap font-mono text-xs">{m.machine_id}</span>
        </label>
      </td>
      <td className="px-3 py-2 text-sm">
        {m.name}
        <span className="ml-2 text-xs capitalize text-muted-foreground">{m.machine_type}</span>
      </td>
      <td className="px-3 py-2">
        <HealthBar health={m.health} />
      </td>
      <td className="px-3 py-2 text-xs">
        {m.scenario ? (
          <span>
            {SCENARIO_INFO[m.scenario].label}{" "}
            <span className="font-mono text-muted-foreground">
              {Math.round(m.scenario_progress * 100)}%
            </span>
          </span>
        ) : (
          <span className="text-muted-foreground">None</span>
        )}
      </td>
      <td className="px-3 py-2">
        <div className="flex flex-wrap items-center justify-end gap-2">
          <select
            className={selectClass}
            value={scenario}
            onChange={(e) => setScenario(e.target.value as Scenario)}
            aria-label={`Scenario for ${m.machine_id}`}
          >
            {SCENARIOS.map((s) => (
              <option key={s} value={s}>
                {SCENARIO_INFO[s].label}
              </option>
            ))}
          </select>
          <select
            className={selectClass}
            value={intensity}
            onChange={(e) => setIntensity(Number(e.target.value))}
            aria-label={`Intensity for ${m.machine_id}`}
          >
            {[0.5, 1, 2].map((i) => (
              <option key={i} value={i}>
                ×{i}
              </option>
            ))}
          </select>
          <Button
            size="sm"
            variant="secondary"
            disabled={busy}
            onClick={() => onScenario(scenario, intensity)}
            aria-label={`Trigger ${SCENARIO_INFO[scenario].label} on ${m.machine_id}`}
          >
            <Zap className="size-3.5" aria-hidden /> Trigger
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={busy || (!m.scenario && m.health >= 0.999)}
            onClick={onReset}
            aria-label={`Reset ${m.machine_id}`}
          >
            <RotateCcw className="size-3.5" aria-hidden /> Reset
          </Button>
        </div>
      </td>
    </tr>
  );
}

export function SimulatorPanel() {
  const [data, setData] = useState<SimulatorStatusOut | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [interval, setIntervalS] = useState(1);
  const [timeScale, setTimeScale] = useState(1);

  const adopt = useCallback((s: SimulatorStatus | null) => {
    setData((cur) => ({ mqtt_connected: cur?.mqtt_connected ?? true, received_at: null, status: s }));
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    api.simulator.status(controller.signal).then(
      (s) => {
        setData(s);
        if (s.status) {
          setIntervalS(s.status.publish_interval_s);
          setTimeScale(s.status.time_scale);
        }
      },
      (err: unknown) => {
        if (!controller.signal.aborted)
          setMessage({ ok: false, text: err instanceof Error ? err.message : "API unreachable" });
      },
    );
    return () => controller.abort();
  }, []);

  const onEvent = useCallback(
    (event: LiveEvent) => {
      if (event.type === "simulator") adopt(event.status);
      if (event.type === "hello" && event.simulator) adopt(event.simulator);
    },
    [adopt],
  );
  const connection = useLiveStream(onEvent);

  const run = async (label: string, action: () => Promise<SimulatorStatusOut>) => {
    setBusy(true);
    setMessage(null);
    try {
      setData(await action());
      setMessage({ ok: true, text: `${label}: confirmed by simulator` });
    } catch (err) {
      setMessage({ ok: false, text: `${label} failed: ${err instanceof Error ? err.message : err}` });
    } finally {
      setBusy(false);
    }
  };

  const status = data?.status ?? null;
  const online = Boolean(status?.online);
  const enabledIds = status?.machines.filter((m) => m.enabled).map((m) => m.machine_id) ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="font-mono text-xs uppercase tracking-[0.2em] text-accent">Simulation</p>
          <h2 className="mt-1 text-xl font-semibold tracking-tight md:text-2xl">Simulator control</h2>
        </div>
        <ConnectionPill state={connection} />
      </div>

      <section className="rounded-lg border border-border bg-card/70 p-4" aria-label="Simulator status">
        <div className="flex flex-wrap items-center gap-3">
          <span
            className={cn(
              "inline-flex items-center gap-2 rounded-md border border-border px-2.5 py-1 text-xs font-medium",
            )}
          >
            <span
              aria-hidden
              className={cn("size-2 rounded-full", online ? (status?.running ? "bg-success" : "bg-warning") : "bg-muted-foreground")}
            />
            {!status ? "No simulator has reported" : !online ? "Simulator offline" : status.running ? "Running" : "Stopped"}
          </span>
          {status && <span className="font-mono text-xs text-muted-foreground">{status.factory_id}</span>}
          <div className="ml-auto flex gap-2">
            <Button size="sm" disabled={busy || !online || status?.running} onClick={() => run("Start", api.simulator.start)}>
              <Play className="size-3.5" aria-hidden /> Start
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={busy || !online || !status?.running}
              onClick={() => run("Stop", api.simulator.stop)}
            >
              <Pause className="size-3.5" aria-hidden /> Stop
            </Button>
          </div>
        </div>

        <dl className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
          <Stat label="Publish interval" value={status ? `${status.publish_interval_s} s` : "—"} />
          <Stat label="Time scale" value={status ? `${status.time_scale}×` : "—"} />
          <Stat label="Messages published" value={status ? status.messages_published.toLocaleString() : "—"} />
          <Stat label="Machines simulated" value={status ? `${enabledIds.length}/${status.machines.length}` : "—"} />
        </dl>

        <div className="mt-4 flex flex-wrap items-end gap-3 border-t border-border pt-4">
          <label className="flex flex-col gap-1 text-[11px] text-muted-foreground">
            Publish interval
            <select className={selectClass} value={interval} onChange={(e) => setIntervalS(Number(e.target.value))}>
              {INTERVALS.map((v) => (
                <option key={v} value={v}>
                  every {v} s
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-[11px] text-muted-foreground">
            Simulation speed
            <select className={selectClass} value={timeScale} onChange={(e) => setTimeScale(Number(e.target.value))}>
              {TIME_SCALES.map((v) => (
                <option key={v} value={v}>
                  {v === 1 ? "real time" : `${v}× faster`}
                </option>
              ))}
            </select>
          </label>
          <Button
            size="sm"
            variant="secondary"
            disabled={busy || !online}
            onClick={() =>
              run("Configure", () =>
                api.simulator.configure({ publish_interval_s: interval, time_scale: timeScale }),
              )
            }
          >
            Apply
          </Button>
          <p className="text-[11px] text-muted-foreground">
            Speed scales how fast scenarios and degradation progress; timestamps stay real.
          </p>
        </div>

        {message && (
          <p
            role="status"
            className={cn(
              "mt-4 rounded-md border px-3 py-2 text-xs",
              message.ok ? "border-success/40 bg-success/10" : "border-destructive/40 bg-destructive/10",
            )}
          >
            {message.text}
          </p>
        )}
        {!online && (
          <p className="mt-4 text-xs text-muted-foreground">
            Start the simulator process to enable controls (see README: “Run the simulator”).
          </p>
        )}
      </section>

      {status && status.machines.length > 0 && (
        <section className="rounded-lg border border-border bg-card/70" aria-label="Simulated machines">
          <div className="border-b border-border p-3">
            <h2 className="text-sm font-semibold">Machines</h2>
            <p className="text-xs text-muted-foreground">
              Untick to stop simulating a machine. Scenarios persist until reset.
            </p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[880px] text-left">
              <thead className="text-[11px] uppercase tracking-wider text-muted-foreground">
                <tr className="border-b border-border">
                  <th className="px-3 py-2 font-medium">Machine</th>
                  <th className="px-3 py-2 font-medium">Name</th>
                  <th className="px-3 py-2 font-medium">Health</th>
                  <th className="px-3 py-2 font-medium">Active scenario</th>
                  <th className="px-3 py-2 text-right font-medium">Inject</th>
                </tr>
              </thead>
              <tbody>
                {status.machines.map((m) => (
                  <MachineRow
                    key={m.machine_id}
                    m={m}
                    busy={busy || !online}
                    onToggle={(enabled) =>
                      run(`${enabled ? "Enable" : "Disable"} ${m.machine_id}`, () =>
                        api.simulator.configure({
                          enabled_machines: enabled
                            ? [...enabledIds, m.machine_id]
                            : enabledIds.filter((id) => id !== m.machine_id),
                        }),
                      )
                    }
                    onScenario={(s, i) =>
                      run(`${SCENARIO_INFO[s].label} on ${m.machine_id}`, () =>
                        api.simulator.scenario(m.machine_id, s, i),
                      )
                    }
                    onReset={() => run(`Reset ${m.machine_id}`, () => api.simulator.reset(m.machine_id))}
                  />
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section aria-label="Scenario reference" className="rounded-lg border border-border bg-card/70 p-4">
        <h2 className="text-sm font-semibold">Scenarios</h2>
        <dl className="mt-3 grid gap-x-6 gap-y-2 sm:grid-cols-2">
          {SCENARIOS.map((s) => (
            <div key={s} className="text-xs">
              <dt className="font-medium">{SCENARIO_INFO[s].label}</dt>
              <dd className="text-muted-foreground">{SCENARIO_INFO[s].effect}</dd>
            </div>
          ))}
        </dl>
      </section>
    </div>
  );
}
