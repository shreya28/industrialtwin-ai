"use client";

import type { CameraControls } from "@react-three/drei";
import { Crosshair, RotateCcw, BellRing } from "lucide-react";
import dynamic from "next/dynamic";
import {
  Component,
  type ReactNode,
  useCallback,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";

import { Button } from "@/components/ui/button";
import { ConnectionPill } from "@/components/telemetry/connection-pill";
import { RiskBadge } from "@/components/predictions/risk-badge";
import { StateBadge } from "@/components/telemetry/state-badge";
import { MachinePanel } from "@/components/twin/machine-panel";
import { TwinLabels } from "@/components/twin/twin-labels";
import { TwinLegend } from "@/components/twin/twin-legend";
import { STATE_ORDER } from "@/lib/telemetry";
import type { AnomalyStatus, RiskLevel } from "@/lib/api";
import { homeView, VIEW_MODES, type ViewMode } from "@/lib/twin";
import { useFleet } from "@/lib/use-fleet";
import { cn } from "@/lib/utils";

// WebGL needs the browser: load the scene client-side only.
const FactoryScene = dynamic(() => import("@/components/twin/factory-scene"), {
  ssr: false,
  loading: () => <SceneMessage>Loading 3D factory…</SceneMessage>,
});

function SceneMessage({ children }: { children: ReactNode }) {
  return (
    <div className="grid h-full place-items-center p-6 text-center text-sm text-muted-foreground">
      <div>{children}</div>
    </div>
  );
}

/** Keeps a WebGL/three.js failure inside the canvas area instead of blanking the page. */
class SceneErrorBoundary extends Component<
  { children: ReactNode },
  { error: string | null }
> {
  state = { error: null as string | null };
  static getDerivedStateFromError(err: unknown) {
    return {
      error: err instanceof Error ? err.message : "3D rendering failed",
    };
  }
  render() {
    if (this.state.error) {
      return (
        <SceneMessage>
          The 3D view could not be displayed ({this.state.error}).
          <br />
          Live data is still available on the Monitoring page.
        </SceneMessage>
      );
    }
    return this.props.children;
  }
}

// Detected once per page load. useSyncExternalStore calls getSnapshot on every render, and
// every probe used to create a new WebGL context: with live data re-rendering each second
// the browser hit its context limit and evicted the 3D scene's own context.
let webglSupport: boolean | undefined;

function detectWebGL(): boolean {
  if (webglSupport !== undefined) return webglSupport;
  try {
    const c = document.createElement("canvas");
    const gl = c.getContext("webgl2") ?? c.getContext("webgl");
    webglSupport = Boolean(gl);
    // Free the probe context right away instead of waiting for garbage collection.
    gl?.getExtension("WEBGL_lose_context")?.loseContext();
  } catch {
    webglSupport = false;
  }
  return webglSupport;
}
const noSubscribe = () => () => undefined;

function Kpi({ label, value }: { label: string; value: number | undefined }) {
  return (
    <div className="rounded-lg border border-border bg-card/70 px-3 py-2">
      <p className="text-[11px] text-muted-foreground">{label}</p>
      <p className="font-mono text-xl font-semibold tabular-nums">
        {value ?? "—"}
      </p>
    </div>
  );
}

export function TwinView() {
  const fleet = useFleet();
  const [mode, setMode] = useState<ViewMode>("normal");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const controlsRef = useRef<CameraControls | null>(null);
  const labelsRef = useRef(new Map<string, HTMLElement>());
  // null during server render; true/false once in the browser.
  const webgl = useSyncExternalStore(noSubscribe, detectWebGL, () => null);

  const selected = fleet.machines.find((m) => m.id === selectedId) ?? null;
  const anomalyStatus = useMemo(
    () =>
      Object.fromEntries(
        Object.values(fleet.assessments).map((a) => [a.machine_id, a.status]),
      ) as Record<string, AnomalyStatus>,
    [fleet.assessments],
  );
  const risks = useMemo(
    () =>
      Object.fromEntries(
        Object.values(fleet.predictions).map((p) => [
          p.machine_id,
          p.failure_risk_level,
        ]),
      ) as Record<string, RiskLevel>,
    [fleet.predictions],
  );
  const sortedMachines = useMemo(
    () =>
      [...fleet.machines].sort(
        (a, b) =>
          STATE_ORDER[a.state] - STATE_ORDER[b.state] ||
          a.machine_id.localeCompare(b.machine_id),
      ),
    [fleet.machines],
  );
  // Only the selected machine's live points are needed; historyVersion re-reads them.
  const livePoints = useMemo(
    () => (selectedId ? [...fleet.history(selectedId)] : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- historyVersion signals new points
    [selectedId, fleet.historyVersion],
  );

  const resetCamera = useCallback(() => {
    setSelectedId(null);
    const c = controlsRef.current;
    if (!c) return;
    const cam = c.camera as { aspect?: number };
    const { position: p, target: t } = homeView(cam.aspect ?? 16 / 9);
    void c.setLookAt(p[0], p[1], p[2], t[0], t[1], t[2], true);
  }, []);

  const o = fleet.overview;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="font-mono text-xs uppercase tracking-[0.2em] text-accent">
            Digital twin
          </p>
          <h2 className="mt-1 text-xl font-semibold tracking-tight md:text-2xl">
            Plant A — factory floor
          </h2>
        </div>
        <ConnectionPill state={fleet.connection} />
      </div>

      <section
        aria-label="Fleet summary"
        className="grid grid-cols-2 gap-3 sm:grid-cols-5"
      >
        <Kpi label="Machines" value={o?.total_machines} />
        <Kpi label="Operational" value={o?.operational_machines} />
        <Kpi label="Warning" value={o?.warning_machines} />
        <Kpi label="Critical" value={o?.critical_machines} />
        <Kpi label="Offline" value={o?.states.offline} />
      </section>

      {fleet.error && (
        <p
          role="alert"
          className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm"
        >
          Could not load machines: {fleet.error}. Is the API running?
        </p>
      )}

      <div className="grid gap-4 xl:grid-cols-[1fr_360px]">
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <div
              role="radiogroup"
              aria-label="Visualization mode"
              className="flex rounded-md border border-border p-0.5"
            >
              {VIEW_MODES.map((v) => (
                <button
                  key={v.id}
                  type="button"
                  role="radio"
                  aria-checked={mode === v.id}
                  onClick={() => setMode(v.id)}
                  className={cn(
                    "rounded px-3 py-1 text-xs transition-colors",
                    mode === v.id
                      ? "bg-secondary text-foreground"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {v.label}
                </button>
              ))}
            </div>
            <Button
              variant="outline"
              size="sm"
              className="ml-auto"
              onClick={resetCamera}
            >
              <RotateCcw className="size-3.5" aria-hidden /> Reset camera
            </Button>
          </div>

          <div className="relative h-[460px] overflow-hidden rounded-lg border border-border bg-[#0b1222] md:h-[600px]">
            {webgl === false ? (
              <SceneMessage>
                This browser cannot display WebGL, so the 3D twin is
                unavailable.
                <br />
                Live data is still available on the Monitoring page.
              </SceneMessage>
            ) : webgl === null || fleet.loading ? (
              <SceneMessage>Loading factory…</SceneMessage>
            ) : fleet.machines.length === 0 && !fleet.error ? (
              <SceneMessage>
                No machines registered yet. Run the register_fleet script (see
                README).
              </SceneMessage>
            ) : (
              <SceneErrorBoundary>
                <FactoryScene
                  machines={fleet.machines}
                  limits={fleet.limits}
                  risks={risks}
                  anomalies={anomalyStatus}
                  mode={mode}
                  selectedId={selectedId}
                  onSelect={setSelectedId}
                  controlsRef={controlsRef}
                  labels={labelsRef}
                />
                <TwinLabels
                  machines={fleet.machines}
                  limits={fleet.limits}
                  risks={risks}
                  anomalies={fleet.assessments}
                  mode={mode}
                  selectedId={selectedId}
                  onSelect={setSelectedId}
                  labels={labelsRef}
                />
              </SceneErrorBoundary>
            )}
            <p className="pointer-events-none absolute bottom-2 left-3 text-[10px] text-muted-foreground">
              Drag to rotate · right-drag to pan · scroll to zoom · click a
              machine to inspect
            </p>
          </div>
        </div>

        <aside className="space-y-4 rounded-lg border border-border bg-card/70 p-4">
          {selected ? (
            <MachinePanel
              key={selected.id}
              machine={selected}
              livePoints={livePoints}
              prediction={fleet.predictions[selected.id]}
              assessment={fleet.assessments[selected.id]}
              onClose={() => setSelectedId(null)}
            />
          ) : (
            <p className="text-sm text-muted-foreground">
              Select a machine in the factory or the list below to inspect it.
            </p>
          )}

          <hr className="border-border" />
          <TwinLegend
            mode={mode}
            machines={fleet.machines}
            risks={risks}
            anomalies={anomalyStatus}
            selected={selected}
            selectedLimits={selected ? fleet.limits[selected.id] : undefined}
          />

          <hr className="border-border" />
          <section aria-label="Machines">
            <h3 className="mb-2 text-xs font-semibold">Machines</h3>
            <ul className="space-y-1">
              {sortedMachines.map((m) => (
                <li key={m.id}>
                  <button
                    type="button"
                    onClick={() => setSelectedId(m.id)}
                    aria-pressed={m.id === selectedId}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs hover:bg-secondary/60",
                      m.id === selectedId && "bg-secondary",
                    )}
                  >
                    <Crosshair
                      className={cn(
                        "size-3.5",
                        m.id === selectedId
                          ? "text-accent"
                          : "text-muted-foreground",
                      )}
                      aria-hidden
                    />
                    <span className="w-16 font-mono">{m.machine_id}</span>
                    <span className="flex-1 truncate text-muted-foreground">
                      {m.name}
                    </span>
                    {fleet.assessments[m.id]?.alert && (
                      <BellRing
                        className="size-3.5 text-[#d03b3b]"
                        aria-label="investigation alert"
                      />
                    )}
                    {(risks[m.id] === "elevated" || risks[m.id] === "high") && (
                      <RiskBadge level={risks[m.id]} className="px-1.5" />
                    )}
                    <StateBadge state={m.state} className="px-1.5" />
                  </button>
                </li>
              ))}
            </ul>
          </section>
        </aside>
      </div>
    </div>
  );
}
