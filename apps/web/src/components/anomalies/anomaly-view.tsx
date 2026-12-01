"use client";

import { BellRing } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { SeverityBadge, StatusBadge } from "@/components/anomalies/badges";
import { ContributionBars } from "@/components/anomalies/contributions";
import { ConnectionPill } from "@/components/telemetry/connection-pill";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  api,
  type AnomalyEpisode,
  type AnomalySummary,
  type DriftEvent,
  type ModelRegistry,
} from "@/lib/api";
import {
  byAttention,
  CATEGORY_LABEL,
  contributionText,
  DRIFT_KIND_LABEL,
  SEVERITY_META,
} from "@/lib/anomalies";
import { cn } from "@/lib/utils";
import { useFleet } from "@/lib/use-fleet";

const WINDOWS = [
  { hours: 6, label: "6 h" },
  { hours: 24, label: "24 h" },
  { hours: 168, label: "7 days" },
];
const dateTime = new Intl.DateTimeFormat(undefined, {
  dateStyle: "short",
  timeStyle: "short",
});
const hourFmt = new Intl.DateTimeFormat(undefined, {
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

type Data = {
  summary: AnomalySummary;
  episodes: AnomalyEpisode[];
  drift: DriftEvent[];
  registry: ModelRegistry | null;
};

function Kpi({
  label,
  value,
  hint,
}: {
  label: string;
  value: number | string;
  hint?: string;
}) {
  return (
    <div className="rounded-lg border border-border bg-card/70 px-3 py-2">
      <p className="text-[11px] text-muted-foreground">{label}</p>
      <p className="font-mono text-xl font-semibold tabular-nums">{value}</p>
      {hint && (
        <p className="truncate text-[10px] text-muted-foreground">{hint}</p>
      )}
    </div>
  );
}

function Timeline({ buckets }: { buckets: AnomalySummary["timeline"] }) {
  const rows = buckets.map((b) => ({
    t: Date.parse(b.start),
    warning: b.warning,
    critical: b.critical,
  }));
  return (
    <figure className="space-y-2">
      <div className="flex gap-4 text-[11px] text-muted-foreground">
        {(["warning", "critical"] as const).map((k) => (
          <span key={k} className="inline-flex items-center gap-1.5">
            <span
              className="size-2.5 rounded-sm"
              style={{ backgroundColor: SEVERITY_META[k].color }}
              aria-hidden
            />
            {SEVERITY_META[k].label}
          </span>
        ))}
        <span>Episodes started per hour</span>
      </div>
      <div className="h-40">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart
            data={rows}
            margin={{ top: 4, right: 8, bottom: 0, left: 0 }}
          >
            <CartesianGrid vertical={false} stroke="var(--border)" />
            <XAxis
              dataKey="t"
              tickFormatter={(t: number) => hourFmt.format(t)}
              tick={{ fill: "var(--muted-foreground)", fontSize: 10 }}
              tickLine={false}
              axisLine={{ stroke: "var(--border)" }}
              minTickGap={24}
            />
            <YAxis
              allowDecimals={false}
              width={28}
              tick={{ fill: "var(--muted-foreground)", fontSize: 10 }}
              tickLine={false}
              axisLine={false}
            />
            <Tooltip
              cursor={{ fill: "var(--secondary)" }}
              contentStyle={{
                background: "var(--popover)",
                border: "1px solid var(--border)",
                fontSize: 12,
              }}
              labelFormatter={(t) => dateTime.format(Number(t))}
              isAnimationActive={false}
            />
            <Bar
              dataKey="warning"
              stackId="s"
              fill={SEVERITY_META.warning.color}
              name="Warning"
              isAnimationActive={false}
            />
            <Bar
              dataKey="critical"
              stackId="s"
              fill={SEVERITY_META.critical.color}
              name="Critical"
              radius={[3, 3, 0, 0]}
              isAnimationActive={false}
            />
          </BarChart>
        </ResponsiveContainer>
      </div>
    </figure>
  );
}

function EpisodeDetail({ ep }: { ep: AnomalyEpisode }) {
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <SeverityBadge severity={ep.severity} />
        <StatusBadge status={ep.status} />
        <span className="text-xs text-muted-foreground">
          {CATEGORY_LABEL[ep.category] ?? ep.category}
        </span>
      </div>
      <ul className="list-inside list-disc text-xs">
        {ep.reasons.map((r) => (
          <li key={r}>{r}</li>
        ))}
      </ul>
      <ContributionBars contributions={ep.contributions} />
      <div className="grid gap-1 text-[11px] text-muted-foreground sm:grid-cols-3">
        {Object.entries(ep.scores).map(([d, s]) => (
          <p key={d}>
            <span className="font-medium text-foreground">
              {d.replace("_", " ")}
            </span>{" "}
            {s.score.toFixed(3)} (warn {s.warning.toFixed(3)} · crit{" "}
            {s.critical.toFixed(3)})
          </p>
        ))}
      </div>
      {ep.novelty && (
        <p className="text-[11px] text-muted-foreground">
          Closest known pattern: {ep.novelty.nearest_known.replace("_", " ")}{" "}
          (distance {ep.novelty.distance} vs radius {ep.novelty.threshold})
        </p>
      )}
      {ep.guard && (
        <p className="text-[11px] text-muted-foreground">
          Prediction inputs {ep.guard.outside ? "outside" : "inside"} the
          training distribution
        </p>
      )}
    </div>
  );
}

export function AnomalyView() {
  const fleet = useFleet();
  const [hours, setHours] = useState(24);
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  const load = useCallback(
    (signal?: AbortSignal) =>
      Promise.all([
        api.anomalies.summary(hours, signal),
        api.anomalies.list(hours, signal),
        api.drift.events(hours, signal),
        api.registry(signal).catch(() => null),
      ]).then(
        ([summary, episodes, drift, registry]) => {
          setData({ summary, episodes, drift, registry });
          setError(null);
        },
        (err: unknown) => {
          if (!signal?.aborted)
            setError(err instanceof Error ? err.message : "Failed to load");
        },
      ),
    [hours],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    const timer = setInterval(() => void load(), 60_000);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [load]);

  const machines = useMemo(
    () =>
      [...fleet.machines].sort(
        (a, b) =>
          byAttention(fleet.assessments[a.id], fleet.assessments[b.id]) ||
          a.machine_id.localeCompare(b.machine_id),
      ),
    [fleet.machines, fleet.assessments],
  );
  const s = data?.summary;
  const episode =
    data?.episodes.find((e) => e.id === selected) ?? data?.episodes[0];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold tracking-tight">
            Anomaly intelligence
          </h2>
          <p className="text-sm text-muted-foreground">
            Multivariate detectors compare every machine with its normal
            behaviour at the current load; drift monitors watch the data and the
            models&apos; errors.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div
            role="radiogroup"
            aria-label="Time window"
            className="flex rounded-md border border-border p-0.5"
          >
            {WINDOWS.map((w) => (
              <button
                key={w.hours}
                type="button"
                role="radio"
                aria-checked={hours === w.hours}
                onClick={() => setHours(w.hours)}
                className={cn(
                  "rounded px-3 py-1 text-xs",
                  hours === w.hours
                    ? "bg-secondary text-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {w.label}
              </button>
            ))}
          </div>
          <ConnectionPill state={fleet.connection} />
        </div>
      </div>

      {error && <p className="text-sm text-destructive">{error}</p>}
      {s && !s.layer_available && (
        <p className="rounded-md border border-border bg-secondary/40 px-3 py-2 text-sm">
          The served model has no anomaly layer (trained before milestone 5).
          Train a new model to enable detection — see{" "}
          <code className="font-mono text-xs">ml/README.md</code>.
        </p>
      )}

      <section
        aria-label="Summary"
        className="grid grid-cols-2 gap-3 sm:grid-cols-4 xl:grid-cols-7"
      >
        <Kpi
          label="Anomalies"
          value={s?.total ?? "—"}
          hint={`episodes, last ${hours} h`}
        />
        <Kpi label="Critical" value={s?.critical ?? "—"} />
        <Kpi label="Warning" value={s?.warning ?? "—"} />
        <Kpi
          label="Investigation alerts"
          value={s?.alerts ?? "—"}
          hint={s ? `${s.unseen_patterns} unseen patterns` : undefined}
        />
        <Kpi
          label="Unusual now"
          value={s?.unusual_machines.length ?? "—"}
          hint={s?.unusual_machines.join(", ") || "none"}
        />
        <Kpi label="Drift events" value={s?.drift_events ?? "—"} />
        <Kpi
          label="Out of distribution"
          value={s?.out_of_distribution ?? "—"}
          hint="episodes"
        />
      </section>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Fleet now</CardTitle>
            <CardDescription>
              Latest assessment per machine (every minute).
            </CardDescription>
          </CardHeader>
          <CardContent className="overflow-x-auto">
            <table className="w-full min-w-[560px] text-sm">
              <thead>
                <tr className="border-b border-border text-left text-xs text-muted-foreground">
                  <th className="py-2 pr-3 font-medium">Machine</th>
                  <th className="py-2 pr-3 font-medium">Status</th>
                  <th className="py-2 pr-3 font-medium">Severity</th>
                  <th className="py-2 font-medium">Top sensors</th>
                </tr>
              </thead>
              <tbody>
                {machines.map((m) => {
                  const a = fleet.assessments[m.id];
                  return (
                    <tr key={m.id} className="border-b border-border/60">
                      <td className="py-2 pr-3">
                        <Link
                          href={`/machines/${m.id}`}
                          className="font-mono text-xs hover:underline"
                        >
                          {m.machine_id}
                        </Link>
                        {a?.alert && (
                          <BellRing
                            className="ml-1.5 inline size-3.5 text-[#d03b3b]"
                            aria-label="investigation alert"
                          />
                        )}
                      </td>
                      <td className="py-2 pr-3">
                        {a ? (
                          <StatusBadge status={a.status} />
                        ) : (
                          <span className="text-xs text-muted-foreground">
                            not assessed
                          </span>
                        )}
                      </td>
                      <td className="py-2 pr-3">
                        {a ? <SeverityBadge severity={a.severity} /> : null}
                      </td>
                      <td className="py-2 text-xs text-muted-foreground">
                        {a ? contributionText(a.contributions) || "—" : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Anomaly timeline</CardTitle>
            <CardDescription>
              {s ? `${s.total} episodes in the last ${hours} h` : "Loading…"}
            </CardDescription>
          </CardHeader>
          <CardContent>{s && <Timeline buckets={s.timeline} />}</CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Episodes and sensor contributions</CardTitle>
          <CardDescription>
            Select an episode to see which sensors drove it.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 lg:grid-cols-[1fr_380px]">
          <div className="max-h-96 overflow-y-auto">
            {data && data.episodes.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No anomaly episodes in this window.
              </p>
            ) : (
              <ul className="space-y-1">
                {data?.episodes.map((ep) => (
                  <li key={ep.id}>
                    <button
                      type="button"
                      onClick={() => setSelected(ep.id)}
                      aria-pressed={episode?.id === ep.id}
                      className={cn(
                        "flex w-full flex-wrap items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs hover:bg-secondary/60",
                        episode?.id === ep.id && "bg-secondary",
                      )}
                    >
                      <span className="w-28 font-mono text-muted-foreground">
                        {dateTime.format(Date.parse(ep.started_at))}
                      </span>
                      <span className="w-16 font-mono">{ep.machine_tag}</span>
                      <SeverityBadge
                        severity={ep.severity}
                        className="px-1.5"
                      />
                      <StatusBadge status={ep.status} className="px-1.5" />
                      <span className="text-muted-foreground">
                        {CATEGORY_LABEL[ep.category] ?? ep.category}
                      </span>
                      {ep.ended_at === null && (
                        <span className="text-[10px] text-accent">ongoing</span>
                      )}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="rounded-md border border-border p-3">
            {episode ? (
              <EpisodeDetail ep={episode} />
            ) : (
              <p className="text-xs text-muted-foreground">
                No episode selected.
              </p>
            )}
          </div>
        </CardContent>
      </Card>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Drift events</CardTitle>
            <CardDescription>
              PSI + Kolmogorov-Smirnov against the training data; ADWIN on
              errors and anomaly scores.
            </CardDescription>
          </CardHeader>
          <CardContent className="max-h-96 overflow-auto">
            {data && data.drift.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No drift detected in this window.
              </p>
            ) : (
              <table className="w-full min-w-[520px] text-xs">
                <thead>
                  <tr className="border-b border-border text-left text-muted-foreground">
                    <th className="py-1.5 pr-2 font-medium">When</th>
                    <th className="py-1.5 pr-2 font-medium">Machine</th>
                    <th className="py-1.5 pr-2 font-medium">Kind</th>
                    <th className="py-1.5 pr-2 font-medium">Feature</th>
                    <th className="py-1.5 font-medium">Statistic</th>
                  </tr>
                </thead>
                <tbody>
                  {data?.drift.map((e) => (
                    <tr
                      key={e.id}
                      className="border-b border-border/60"
                      title={e.recommendation ?? undefined}
                    >
                      <td className="py-1.5 pr-2 font-mono text-muted-foreground">
                        {dateTime.format(Date.parse(e.detected_at))}
                      </td>
                      <td className="py-1.5 pr-2 font-mono">
                        {e.machine_tag ?? "fleet"}
                      </td>
                      <td className="py-1.5 pr-2">
                        {DRIFT_KIND_LABEL[e.kind] ?? e.kind}
                        {e.severity === "major" && (
                          <span className="ml-1 text-[10px] font-semibold">
                            major
                          </span>
                        )}
                      </td>
                      <td className="py-1.5 pr-2 font-mono">
                        {e.feature ?? "—"}
                      </td>
                      <td className="py-1.5 font-mono">
                        {e.method === "psi+ks"
                          ? `PSI ${e.statistic.toFixed(2)}`
                          : `Δ ${e.statistic.toFixed(3)}`}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Model adaptation</CardTitle>
            <CardDescription>
              Versions, evaluation gates and promotion history.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {data?.registry ? (
              <>
                <p>
                  Champion{" "}
                  <span className="font-mono">
                    {data.registry.champion ?? "—"}
                  </span>{" "}
                  · serving{" "}
                  <span className="font-mono">
                    {data.registry.served ?? "—"}
                  </span>
                </p>
                <ul className="space-y-1.5">
                  {data.registry.versions.slice(0, 6).map((v) => (
                    <li
                      key={v.version}
                      className="rounded-md border border-border/60 px-2 py-1.5"
                    >
                      <p className="flex flex-wrap items-center gap-2">
                        <span className="font-mono">{v.version}</span>
                        <span className="rounded bg-secondary px-1.5 py-0.5 text-[10px] uppercase tracking-wide">
                          {v.status}
                        </span>
                        {v.has_anomaly_layer === false && (
                          <span className="text-[10px] text-muted-foreground">
                            M4 bundle
                          </span>
                        )}
                      </p>
                      {v.gates && (
                        <p className="mt-1 text-[11px] text-muted-foreground">
                          Gates {v.gates.gates.filter((g) => g.passed).length}/
                          {v.gates.gates.length} passed
                          {v.gates.gates.some((g) => !g.passed) &&
                            ` — failed: ${v.gates.gates
                              .filter((g) => !g.passed)
                              .map((g) => g.name)
                              .join(", ")}`}
                        </p>
                      )}
                      {v.note && (
                        <p className="mt-0.5 text-[11px] text-muted-foreground">
                          {v.note}
                        </p>
                      )}
                    </li>
                  ))}
                </ul>
                {data.registry.history.length > 0 && (
                  <ul className="space-y-0.5 text-[11px] text-muted-foreground">
                    {data.registry.history.slice(0, 5).map((h) => (
                      <li key={`${h.at}-${h.action}`}>
                        {dateTime.format(Date.parse(h.at))} · {h.action}{" "}
                        <span className="font-mono">{h.version}</span>
                        {h.from && (
                          <>
                            {" "}
                            (from <span className="font-mono">{h.from}</span>)
                          </>
                        )}{" "}
                        — {h.reason}
                      </li>
                    ))}
                  </ul>
                )}
                <details className="text-[11px] text-muted-foreground">
                  <summary className="cursor-pointer">Promotion rules</summary>
                  <ul className="mt-1 list-inside list-disc space-y-0.5">
                    {data.registry.rules.map((r) => (
                      <li key={r}>{r}</li>
                    ))}
                  </ul>
                </details>
              </>
            ) : (
              <p className="text-muted-foreground">
                No model registry available.
              </p>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
