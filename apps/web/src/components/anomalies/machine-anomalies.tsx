"use client";

import { BellRing, ScanSearch } from "lucide-react";
import { useEffect, useState } from "react";

import { SeverityBadge, StatusBadge } from "@/components/anomalies/badges";
import { ContributionBars } from "@/components/anomalies/contributions";
import { api, type AnomalyAssessment, type AnomalyEpisode } from "@/lib/api";
import { CATEGORY_LABEL } from "@/lib/anomalies";

const dateTime = new Intl.DateTimeFormat(undefined, {
  dateStyle: "short",
  timeStyle: "short",
});

/** Machine page: latest anomaly assessment, sensor contributions, recent episodes. */
export function MachineAnomalies({
  machineId,
  live,
}: {
  machineId: string;
  /** Newer assessment from the live stream (replaces the fetched one). */
  live?: AnomalyAssessment;
}) {
  const [fetched, setFetched] = useState<{
    latest: AnomalyAssessment | null;
    episodes: AnomalyEpisode[];
  } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    api.anomalies
      .machine(machineId, controller.signal)
      .then(setFetched, (err: unknown) => {
        if (!controller.signal.aborted)
          setError(err instanceof Error ? err.message : "Failed to load");
      });
    return () => controller.abort();
  }, [machineId, live?.severity, live?.status]);

  const a = live ?? fetched?.latest ?? null;
  if (error)
    return (
      <p className="text-xs text-muted-foreground">
        Anomaly data unavailable: {error}
      </p>
    );
  if (!a) {
    return (
      <div className="flex items-start gap-2 rounded-lg border border-dashed border-border p-4 text-sm text-muted-foreground">
        <ScanSearch
          className="mt-0.5 size-4 shrink-0 text-accent"
          aria-hidden
        />
        Not assessed yet — needs a model with the anomaly layer and 30 minutes
        of recent data.
      </div>
    );
  }
  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge status={a.status} />
          <SeverityBadge severity={a.severity} />
          {a.alert && (
            <span className="inline-flex items-center gap-1 text-xs font-medium text-[#d03b3b]">
              <BellRing className="size-3.5" aria-hidden /> Investigation alert
            </span>
          )}
          <span className="text-xs text-muted-foreground">
            {CATEGORY_LABEL[a.category] ?? a.category} · data{" "}
            {Math.round(a.data_completeness * 100)}%
          </span>
        </div>
        <ul className="list-inside list-disc text-xs">
          {a.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
        {a.contributions.length > 0 && (
          <ContributionBars contributions={a.contributions} />
        )}
        <p className="text-[11px] text-muted-foreground">
          Deviation from normal at this load (standard deviations):{" "}
          {Object.entries(a.residuals)
            .map(
              ([k, v]) =>
                `${k.split("_")[0]} ${v > 0 ? "+" : ""}${v.toFixed(1)}`,
            )
            .join(" · ")}
        </p>
      </div>
      <div>
        <h4 className="mb-1.5 text-xs font-semibold">Episodes (24 h)</h4>
        {fetched && fetched.episodes.length === 0 ? (
          <p className="text-xs text-muted-foreground">None.</p>
        ) : (
          <ul className="space-y-1 text-xs">
            {fetched?.episodes.slice(0, 8).map((ep) => (
              <li key={ep.id} className="flex flex-wrap items-center gap-1.5">
                <time
                  className="font-mono text-muted-foreground"
                  dateTime={ep.started_at}
                >
                  {dateTime.format(Date.parse(ep.started_at))}
                </time>
                <SeverityBadge severity={ep.severity} className="px-1.5" />
                <span className="text-muted-foreground">
                  {CATEGORY_LABEL[ep.category] ?? ep.category}
                </span>
                {ep.ended_at === null && (
                  <span className="text-[10px] text-accent">ongoing</span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
