"use client";

import { CheckCircle2, Lightbulb, TriangleAlert } from "lucide-react";

import { SimTag } from "@/components/simulation/shared";
import type { Recommendation } from "@/lib/api";
import { cn } from "@/lib/utils";

const EXPECTED_LABEL: Record<string, string> = {
  energy_kw: "Power",
  health_stress: "Health stress",
  energy_per_output: "Energy per output",
  downtime_risk: "Downtime risk",
  output_pct: "Output",
};

const ICON = { optimize: Lightbulb, keep: CheckCircle2, constraint: TriangleAlert } as const;

/** One AI recommendation: what to change, why, and the simulated effect. */
export function RecommendationCard({
  rec,
  compact = false,
}: {
  rec: Recommendation;
  compact?: boolean;
}) {
  const Icon = ICON[rec.kind];
  return (
    <article
      className={cn(
        "rounded-lg border bg-card/70",
        compact ? "p-3" : "p-4",
        rec.kind === "constraint" ? "border-[#fab219]/60" : "border-border",
      )}
    >
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h4 className="inline-flex items-center gap-1.5 text-sm font-semibold">
          <Icon
            className={cn("size-4", rec.kind === "constraint" ? "text-[#fab219]" : "text-accent")}
            aria-hidden
          />
          {rec.title}
        </h4>
        <SimTag />
      </header>
      {rec.actions.length > 0 && (
        <ul className="mb-2 space-y-0.5 text-sm">
          {rec.actions.map((a) => (
            <li key={a} className="font-medium">
              → {a}
            </li>
          ))}
        </ul>
      )}
      <div className={cn("grid gap-3", !compact && "md:grid-cols-2")}>
        <div>
          <p className="text-[11px] uppercase tracking-wide text-muted-foreground">Why</p>
          <ul className="list-disc space-y-0.5 pl-4 text-xs">
            {rec.why.filter(Boolean).map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </div>
        {Object.keys(rec.expected).length > 0 && (
          <div>
            <p className="text-[11px] uppercase tracking-wide text-muted-foreground">
              Expected (simulated)
            </p>
            <table className="w-full text-xs">
              <tbody className="font-mono tabular-nums">
                {Object.entries(rec.expected).map(([k, e]) => (
                  <tr key={k}>
                    <td className="py-0.5 font-sans">{EXPECTED_LABEL[k] ?? k}</td>
                    <td className="py-0.5 text-right">
                      {e.current.toFixed(3)} → {e.recommended.toFixed(3)}
                    </td>
                    <td className="py-0.5 pl-2 text-right text-muted-foreground">
                      {e.change_pct === null || e.change_pct === undefined
                        ? ""
                        : `${e.change_pct > 0 ? "+" : e.change_pct < 0 ? "−" : ""}${Math.abs(e.change_pct).toFixed(1)} %`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      <p className="mt-2 text-[10px] text-muted-foreground">{rec.note}</p>
    </article>
  );
}
