"use client";

import { AlertTriangle, BellRing } from "lucide-react";
import type { RefObject } from "react";

import { machineLabelKey, zoneLabelKey } from "@/components/twin/label-anchors";
import type {
  AnomalyAssessment,
  Limit,
  MachineSummary,
  RiskLevel,
} from "@/lib/api";
import { RISK_COLOR, RISK_LABEL } from "@/lib/predictions";
import { STATE_COLOR } from "@/lib/status";
import { machineTint, type ViewMode, ZONES } from "@/lib/twin";
import { cn } from "@/lib/utils";

/**
 * DOM labels drawn over the canvas: machine tags (clickable, with state) and zone names.
 * Positioned every frame by LabelProjector; they start hidden until first projected.
 */
export function TwinLabels({
  machines,
  limits,
  risks,
  anomalies,
  mode,
  selectedId,
  onSelect,
  labels,
}: {
  machines: MachineSummary[];
  limits: Record<string, Partial<Record<string, Limit>>>;
  risks: Record<string, RiskLevel>;
  anomalies: Record<string, AnomalyAssessment>;
  mode: ViewMode;
  selectedId: string | null;
  onSelect: (id: string) => void;
  labels: RefObject<Map<string, HTMLElement>>;
}) {
  const register = (key: string) => (el: HTMLElement | null) => {
    if (el) labels.current.set(key, el);
    else labels.current.delete(key);
  };
  const base = "absolute left-0 top-0 invisible will-change-transform";

  return (
    // @container: on narrow canvases (phones) zone names hide and machine tags shrink.
    <div
      className="@container pointer-events-none absolute inset-0 overflow-hidden"
      aria-label="Machine labels"
    >
      {Object.values(ZONES)
        .filter((z) => z.id !== "unassigned")
        .map((z) => (
          <span
            key={z.id}
            ref={register(zoneLabelKey(z.id))}
            className={cn(
              base,
              "whitespace-nowrap font-mono text-[10px] uppercase tracking-[0.18em] text-muted-foreground @max-xl:hidden",
            )}
          >
            {z.label}
          </span>
        ))}
      {machines.map((m) => {
        const selected = m.id === selectedId;
        return (
          <button
            key={m.id}
            ref={register(machineLabelKey(m.id))}
            type="button"
            onClick={() => onSelect(m.id)}
            data-machine-id={m.machine_id}
            data-backend-id={m.id}
            data-state={m.state}
            data-tint={machineTint(
              mode,
              m,
              limits[m.id],
              risks[m.id],
              anomalies[m.id]?.status,
            )}
            data-risk={risks[m.id] ?? "none"}
            data-anomaly={anomalies[m.id]?.status ?? "none"}
            aria-pressed={selected}
            className={cn(
              base,
              "pointer-events-auto flex items-center gap-1.5 whitespace-nowrap rounded-md border px-2 py-1 font-mono text-[11px] shadow-lg backdrop-blur",
              "@max-xl:gap-1 @max-xl:px-1 @max-xl:py-0.5 @max-xl:text-[8px]",
              selected
                ? "border-[#38d3f5] bg-background/90 text-foreground"
                : "border-border bg-background/70 text-foreground/90 hover:bg-background/90",
            )}
          >
            <span
              aria-hidden
              className="size-2 rounded-full"
              style={{ backgroundColor: STATE_COLOR[m.state] }}
            />
            {/* Narrow canvases show only the number (e.g. "101"); the model shows the type. */}
            <span aria-hidden className="@max-xl:hidden">
              {m.machine_id}
            </span>
            <span aria-hidden className="hidden @max-xl:inline">
              {m.machine_id.split("-").pop()}
            </span>
            {anomalies[m.id]?.alert && (
              <BellRing
                aria-hidden
                className="size-3 text-[#d03b3b] @max-xl:size-2"
              />
            )}
            {(risks[m.id] === "elevated" || risks[m.id] === "high") && (
              <AlertTriangle
                aria-hidden
                className="size-3 @max-xl:size-2"
                style={{ color: RISK_COLOR[risks[m.id]] }}
              />
            )}
            <span className="sr-only">
              {m.machine_id}, {m.state}
              {risks[m.id] ? `, ${RISK_LABEL[risks[m.id]].toLowerCase()}` : ""}
              {anomalies[m.id]?.alert ? ", investigation alert" : ""}
            </span>
          </button>
        );
      })}
    </div>
  );
}
