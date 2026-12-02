"use client";

import { ArrowUpRight, FlaskConical } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { RecommendationCard } from "@/components/simulation/recommendation-card";
import { api, type MachineRecommendations as Recs } from "@/lib/api";
import { describePoint } from "@/lib/simulation";

/**
 * Simulated optimisation recommendations for one machine's current operating point, with
 * a link into the Simulation Lab. Used on the machine page and in the 3D twin panel.
 */
export function MachineRecommendations({
  machineId,
  compact = false,
}: {
  machineId: string;
  compact?: boolean;
}) {
  // Tagged with the machine it belongs to: switching machines shows "loading" again.
  const [state, setState] = useState<
    { id: string; recs: Recs } | { id: string; error: string } | null
  >(null);

  useEffect(() => {
    const controller = new AbortController();
    api.simulations.recommendations(machineId, controller.signal).then(
      (recs) => setState({ id: machineId, recs }),
      (err: unknown) => {
        if (!controller.signal.aborted)
          setState({ id: machineId, error: err instanceof Error ? err.message : "Unavailable" });
      },
    );
    return () => controller.abort();
  }, [machineId]);

  const current = state && state.id === machineId ? state : null;
  const recs = current && "recs" in current ? current.recs : null;
  const error = current && "error" in current ? current.error : null;

  const link = (
    <Link
      href={`/simulation?machine=${encodeURIComponent(machineId)}`}
      className="inline-flex items-center gap-1 text-xs text-accent hover:underline"
    >
      Open in Simulation Lab <ArrowUpRight className="size-3.5" aria-hidden />
    </Link>
  );

  if (error || !recs) {
    return (
      <div className="space-y-2">
        <div className="flex items-start gap-2 rounded-lg border border-dashed border-border p-3 text-xs text-muted-foreground">
          <FlaskConical className="mt-0.5 size-3.5 shrink-0 text-accent" aria-hidden />
          {error ?? "Simulating operating points…"}
        </div>
        {link}
      </div>
    );
  }

  const first = recs.items[0];
  if (compact) {
    return (
      <div className="space-y-1.5 text-xs">
        <p className="font-medium">{first.title}</p>
        {first.actions.map((a) => (
          <p key={a}>→ {a}</p>
        ))}
        {first.why[0] && <p className="text-muted-foreground">{first.why[0]}</p>}
        <p className="text-[10px] text-muted-foreground">
          Simulated at the current point ({describePoint(recs.context.current, false)}); physical
          control disabled.
        </p>
        {link}
      </div>
    );
  }
  return (
    <div className="space-y-2">
      <p className="text-[11px] text-muted-foreground">
        From the {recs.context.current_source} ({describePoint(recs.context.current, false)}), demand{" "}
        {recs.demand_pct.toFixed(1)} % of rated, equal weights on energy, health, efficiency and
        downtime risk.
      </p>
      {recs.items.map((r, i) => (
        <RecommendationCard key={i} rec={r} compact />
      ))}
      {link}
    </div>
  );
}
