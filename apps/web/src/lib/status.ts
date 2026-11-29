import type { MachineState } from "@/lib/api";

/**
 * Fixed status palette (dataviz status roles). Reserved for machine state — never used for
 * data series — and always shown together with an icon or a text label.
 */
export const STATE_COLOR: Record<MachineState, string> = {
  normal: "#0ca30c",
  degraded: "#fab219",
  warning: "#ec835a",
  critical: "#d03b3b",
  offline: "#7d879b",
};

export const STATE_LABEL: Record<MachineState, string> = {
  normal: "Normal",
  degraded: "Degraded",
  warning: "Warning",
  critical: "Critical",
  offline: "Offline",
};
