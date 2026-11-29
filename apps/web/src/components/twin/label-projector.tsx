"use client";

import { useFrame, useThree } from "@react-three/fiber";
import type { RefObject } from "react";
import { Vector3 } from "three";

import type { Anchor } from "@/components/twin/label-anchors";

const v = new Vector3();

/**
 * Each frame, projects every anchor to canvas pixels and positions the DOM label registered
 * under the same key. Labels behind the camera are hidden; nearer labels stack on top.
 * Writes styles directly (no React state), so it costs no re-renders.
 */
export function LabelProjector({
  anchors,
  labels,
}: {
  anchors: Anchor[];
  labels: RefObject<Map<string, HTMLElement>>;
}) {
  const camera = useThree((s) => s.camera);
  const size = useThree((s) => s.size);

  useFrame(() => {
    const map = labels.current;
    for (const a of anchors) {
      const el = map.get(a.key);
      if (!el) continue;
      v.set(a.position[0], a.position[1], a.position[2]).project(camera);
      if (v.z > 1 || v.z < -1) {
        el.style.visibility = "hidden";
        continue;
      }
      const x = ((v.x + 1) / 2) * size.width;
      const y = ((1 - v.y) / 2) * size.height;
      el.style.visibility = "visible";
      el.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0) translate(-50%, -100%)`;
      el.style.zIndex = String(Math.round((1 - v.z) * 1000));
    }
  });

  return null;
}
