"use client";

import { Line, LineChart, ResponsiveContainer, Tooltip, YAxis } from "recharts";

import type { MetricKey } from "@/lib/api";
import { formatMetric, METRIC_META, type SeriesPoint } from "@/lib/telemetry";

const SERIES_COLOR = "#3987e5"; // validated on the dark surface (see metric-chart.tsx)

const timeFmt = new Intl.DateTimeFormat(undefined, {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

/** Small single-series trend with a hover tooltip (title names the series; no legend). */
export function Sparkline({ metric, points }: { metric: MetricKey; points: SeriesPoint[] }) {
  const latest = points.length ? points[points.length - 1][metric] : null;
  return (
    <div className="rounded-md border border-border bg-background/40 p-2">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-[11px] text-muted-foreground">{METRIC_META[metric].label}</span>
        <span className="font-mono text-xs tabular-nums">{formatMetric(metric, latest)}</span>
      </div>
      <div className="h-10">
        {points.length < 2 ? (
          <p className="pt-3 text-center text-[10px] text-muted-foreground">waiting for data…</p>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={points} margin={{ top: 4, right: 2, bottom: 2, left: 2 }}>
              <YAxis hide domain={["auto", "auto"]} />
              <Tooltip
                isAnimationActive={false}
                cursor={{ stroke: "var(--muted-foreground)", strokeWidth: 1 }}
                content={({ active, payload }) => {
                  const p = payload?.[0]?.payload as SeriesPoint | undefined;
                  if (!active || !p) return null;
                  return (
                    <div className="rounded border border-border bg-popover px-2 py-1 text-[10px] shadow">
                      <span className="font-mono text-muted-foreground">{timeFmt.format(p.t)}</span>{" "}
                      {formatMetric(metric, p[metric])}
                    </div>
                  );
                }}
              />
              <Line
                dataKey={metric}
                type="linear"
                stroke={SERIES_COLOR}
                strokeWidth={2}
                dot={false}
                isAnimationActive={false}
                connectNulls={false}
              />
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>
    </div>
  );
}
