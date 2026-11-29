/**
 * 3D anchor points for the twin's screen labels (machine tags and zone names).
 *
 * Labels are plain DOM elements rendered by React outside the WebGL canvas; a single
 * per-frame projector inside the canvas moves them to their anchor's screen position.
 * (One loop instead of a React root per label — and the label content can never be
 * left un-rendered.)
 */

import type { MachineSummary, MachineType } from "@/lib/api";
import { MODEL_HEIGHT, type Placement, ZONES } from "@/lib/twin";

export type Anchor = { key: string; position: [number, number, number] };

export const PAD_DEPTH = 6.2;

export const zoneLabelKey = (zoneId: string) => `zone:${zoneId}`;
export const machineLabelKey = (id: string) => `machine:${id}`;

export function zoneAnchors(): Anchor[] {
  return Object.values(ZONES)
    .filter((z) => z.id !== "unassigned")
    .map((z) => ({
      key: zoneLabelKey(z.id),
      position: [z.center[0], 0.05, z.center[1] + PAD_DEPTH / 2 + 0.45],
    }));
}

export function machineAnchors(
  machines: Pick<MachineSummary, "id" | "machine_type">[],
  layout: Map<string, Placement>,
): Anchor[] {
  const anchors: Anchor[] = [];
  for (const m of machines) {
    const p = layout.get(m.id);
    if (!p) continue;
    const height = MODEL_HEIGHT[m.machine_type as MachineType] ?? MODEL_HEIGHT.generic;
    anchors.push({
      key: machineLabelKey(m.id),
      position: [p.position[0], height + 0.45, p.position[2]],
    });
  }
  return anchors;
}
