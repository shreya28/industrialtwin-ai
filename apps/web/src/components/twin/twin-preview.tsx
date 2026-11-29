"use client";

import dynamic from "next/dynamic";

// WebGL needs the browser; skip prerendering for the canvas.
const TwinScene = dynamic(() => import("./twin-scene"), {
  ssr: false,
  loading: () => (
    <div className="grid h-full place-items-center font-mono text-xs text-muted-foreground">
      Loading 3D scene…
    </div>
  ),
});

export function TwinPreview() {
  return (
    <div className="relative h-[340px] overflow-hidden rounded-lg border border-border md:h-[420px]">
      <TwinScene />
      <div className="pointer-events-none absolute left-3 top-3 rounded-md border border-border bg-background/70 px-2.5 py-1.5 backdrop-blur-sm">
        <p className="text-xs font-medium">PMP-01 · Centrifugal pump skid</p>
        <p className="font-mono text-[10px] text-muted-foreground">Geometry preview · telemetry not connected</p>
      </div>
    </div>
  );
}
