/**
 * Digital-twin logic with no 3D dependencies (unit-tested in twin.test.ts):
 *  - where each machine stands on the factory floor,
 *  - how sensor values map to colours, relative to each machine's own limits,
 *  - how live RPM maps to on-screen rotation.
 */

import type {
  Limit,
  MachineState,
  MachineSummary,
  MachineType,
  RiskLevel,
  AnomalyStatus,
} from "@/lib/api";
import { STATUS_META } from "@/lib/anomalies";
import { RISK_COLOR } from "@/lib/predictions";
import { STATE_COLOR } from "@/lib/status";

// --- layout ----------------------------------------------------------------------------------

export type Zone = {
  id: string;
  label: string;
  /** Centre of the zone on the floor (x, z), in metres. */
  center: [number, number];
  /** Machines are placed along x within the zone, this far apart. */
  spacing: number;
};

/**
 * One production zone per machine type. A new machine of a known type is placed
 * automatically in its zone; an unknown type goes to the "unassigned" bay.
 */
export const ZONES: Record<MachineType | "unassigned", Zone> = {
  pump: {
    id: "pump",
    label: "Pumping station",
    center: [-9, -5],
    spacing: 4.5,
  },
  compressor: {
    id: "compressor",
    label: "Compressor house",
    center: [0, -5],
    spacing: 4.5,
  },
  fan: {
    id: "fan",
    label: "Cooling & ventilation",
    center: [9, -5],
    spacing: 4.5,
  },
  motor: { id: "motor", label: "Drive hall", center: [-4.5, 5], spacing: 4.5 },
  gearbox: {
    id: "gearbox",
    label: "Process drives",
    center: [6, 5],
    spacing: 4.5,
  },
  unassigned: {
    id: "unassigned",
    label: "Unassigned bay",
    center: [0, 13],
    spacing: 3.5,
  },
};

export type Placement = { zone: Zone; position: [number, number, number] };

/**
 * Deterministic placement: group by machine type, sort by machine id, spread along x around
 * the zone centre. Depends only on (id, type), so it is stable across live updates.
 */
export function layoutMachines(
  machines: Pick<MachineSummary, "id" | "machine_id" | "machine_type">[],
): Map<string, Placement> {
  const byZone = new Map<Zone, typeof machines>();
  for (const m of machines) {
    const zone = ZONES[m.machine_type as MachineType] ?? ZONES.unassigned;
    byZone.set(zone, [...(byZone.get(zone) ?? []), m]);
  }
  const placements = new Map<string, Placement>();
  for (const [zone, group] of byZone) {
    const sorted = [...group].sort((a, b) =>
      a.machine_id.localeCompare(b.machine_id),
    );
    sorted.forEach((m, i) => {
      const offset = (i - (sorted.length - 1) / 2) * zone.spacing;
      placements.set(m.id, {
        zone,
        position: [zone.center[0] + offset, 0, zone.center[1]],
      });
    });
  }
  return placements;
}

/** Height (m) of each machine model's top, used to place its label. */
export const MODEL_HEIGHT: Record<MachineType | "generic", number> = {
  pump: 1.85,
  motor: 1.75,
  compressor: 1.95,
  fan: 1.95,
  gearbox: 1.75,
  generic: 1.4,
};

/** Default camera: an elevated view over the whole floor. */
export const HOME_VIEW = {
  position: [0, 21, 25] as const,
  target: [0, 0, 0.5] as const,
};

/**
 * Home view for a canvas of the given aspect ratio (width / height). The floor is wide, so
 * on narrow (portrait) canvases the camera pulls back along its view direction to fit it.
 */
export function homeView(aspect: number): {
  position: [number, number, number];
  target: [number, number, number];
} {
  const [tx, ty, tz] = HOME_VIEW.target;
  const scale = Math.max(1, 1.45 / Math.max(aspect, 0.1));
  const [px, py, pz] = HOME_VIEW.position;
  return {
    position: [
      tx + (px - tx) * scale,
      ty + (py - ty) * scale,
      tz + (pz - tz) * scale,
    ],
    target: [tx, ty, tz],
  };
}

// --- colour mapping --------------------------------------------------------------------------

export type ViewMode =
  "normal" | "temperature" | "vibration" | "health" | "risk" | "anomalies";

export const VIEW_MODES: { id: ViewMode; label: string }[] = [
  { id: "normal", label: "Normal" },
  { id: "temperature", label: "Temperature" },
  { id: "vibration", label: "Vibration" },
  { id: "health", label: "Machine health" },
  { id: "risk", label: "Failure risk" },
  { id: "anomalies", label: "Anomalies" },
];

/** Where the warning limit sits on the 0..1 scale (the alarm limit is 1). */
export const WARN_POSITION = 2 / 3;

/**
 * Position of a value on a scale anchored to the machine's limits: the alarm limit is 1,
 * the warning limit is 2/3, and 0 lies as far below the warning limit as twice the
 * warning→alarm distance. Scale-free, so every machine reads the same way.
 * Returns null without a value or without both high limits.
 */
export function limitRatio(
  value: number | null | undefined,
  limit: Limit | undefined,
) {
  if (value === null || value === undefined || !limit) return null;
  const { warn_high: warn, alarm_high: alarm } = limit;
  if (warn === null || alarm === null || alarm <= warn) return null;
  const span = alarm - warn; // = 1/3 of the scale
  const zero = warn - 2 * span;
  return Math.min(1, Math.max(0, (value - zero) / (3 * span)));
}

/** The scale's value at a given ratio (inverse of limitRatio) — for legend tick labels. */
export function valueAtRatio(ratio: number, limit: Limit): number | null {
  const { warn_high: warn, alarm_high: alarm } = limit;
  if (warn === null || alarm === null || alarm <= warn) return null;
  const span = alarm - warn;
  return warn - 2 * span + ratio * 3 * span;
}

/**
 * Sequential one-hue ramp (dataviz blue, steps 700 -> 100). On the dark scene the low end is
 * dark and recedes; high values are bright. Status colours are not used here, so the
 * temperature/vibration views never compete with machine state colours.
 */
export const SEQUENTIAL_RAMP = [
  "#0d366b",
  "#104281",
  "#184f95",
  "#1c5cab",
  "#256abf",
  "#2a78d6",
  "#3987e5",
  "#5598e7",
  "#6da7ec",
  "#86b6ef",
  "#9ec5f4",
  "#b7d3f6",
  "#cde2fb",
] as const;

function hexToRgb(hex: string): [number, number, number] {
  const n = Number.parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function rgbToHex([r, g, b]: [number, number, number]): string {
  return `#${[r, g, b].map((c) => Math.round(c).toString(16).padStart(2, "0")).join("")}`;
}

/** Colour at position t (0..1) along the sequential ramp, interpolated between steps. */
export function rampColor(t: number): string {
  const x = Math.min(1, Math.max(0, t)) * (SEQUENTIAL_RAMP.length - 1);
  const i = Math.min(Math.floor(x), SEQUENTIAL_RAMP.length - 2);
  const f = x - i;
  const a = hexToRgb(SEQUENTIAL_RAMP[i]);
  const b = hexToRgb(SEQUENTIAL_RAMP[i + 1]);
  return rgbToHex([
    a[0] + (b[0] - a[0]) * f,
    a[1] + (b[1] - a[1]) * f,
    a[2] + (b[2] - a[2]) * f,
  ]);
}

/** Neutral machine finish used in the normal view and when a value is unavailable. */
export const NEUTRAL_BODY = "#5b6f94";
export const NO_DATA_BODY = "#3a4252";

/** Body tint for a machine in the given view mode. */
export function machineTint(
  mode: ViewMode,
  machine: Pick<MachineSummary, "state" | "latest">,
  limits: Partial<Record<string, Limit>> | undefined,
  risk?: RiskLevel | null,
  anomaly?: AnomalyStatus | null,
): string {
  if (mode === "normal")
    return machine.state === "offline" ? NO_DATA_BODY : NEUTRAL_BODY;
  if (mode === "health") return STATE_COLOR[machine.state];
  // Predicted failure risk; machines without a prediction (or offline) show no colour.
  if (mode === "risk")
    return risk && machine.state !== "offline"
      ? RISK_COLOR[risk]
      : NO_DATA_BODY;
  // Anomaly status (known / unseen / uncertain); no assessment (or offline) shows no colour.
  if (mode === "anomalies") {
    return anomaly && machine.state !== "offline"
      ? STATUS_META[anomaly].color
      : NO_DATA_BODY;
  }
  if (machine.state === "offline") return NO_DATA_BODY; // stale values are not shown as live
  const metric = mode === "temperature" ? "temperature_c" : "vibration_mm_s";
  const ratio = limitRatio(machine.latest?.metrics[metric], limits?.[metric]);
  return ratio === null ? NO_DATA_BODY : rampColor(ratio);
}

// --- motion ----------------------------------------------------------------------------------

/**
 * On-screen rotation speed (rad/s) for a shaft turning at `rpm`. Real speeds would strobe,
 * so 3600 rpm maps to 12 rad/s; relative speeds between machines are preserved
 * (a 60 rpm kiln gearbox turns 50x slower than a 3000 rpm pump).
 */
export function spinRate(rpm: number | null | undefined): number {
  if (!rpm || rpm <= 0) return 0;
  return (Math.min(rpm, 3600) / 3600) * 12;
}

/** Visual shake amplitude (m): barely visible when healthy, clear near/over the alarm limit. */
export function shakeAmplitude(vibrationRatio: number | null): number {
  if (vibrationRatio === null) return 0;
  return 0.002 + 0.03 * Math.max(0, vibrationRatio - 0.55);
}

export function isAlerting(state: MachineState): boolean {
  return state === "warning" || state === "critical";
}
