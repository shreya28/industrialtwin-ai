"use client";

import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import type { Limit, MetricKey } from "@/lib/api";
import { formatMetric, limitLines, METRIC_META, type SeriesPoint } from "@/lib/telemetry";

// Validated with the dataviz palette checker against the dark card surface (#111b30).
const SERIES_COLOR = "#3987e5";
const LIMIT_COLOR = { warning: "#fab219", alarm: "#d03b3b" } as const;

const timeFmt = new Intl.DateTimeFormat(undefined, {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

type TooltipProps = {
  active?: boolean;
  payload?: { value?: number | null; payload?: SeriesPoint }[];
  metric: MetricKey;
};

function ChartTooltip({ active, payload, metric }: TooltipProps) {
  const entry = payload?.[0];
  if (!active || !entry?.payload) return null;
  return (
    <div className="rounded-md border border-border bg-popover px-2.5 py-1.5 text-xs shadow-lg">
      <p className="font-mono text-muted-foreground">{timeFmt.format(entry.payload.t)}</p>
      <p className="font-medium">{formatMetric(metric, entry.value ?? null)}</p>
    </div>
  );
}

/** One metric for one machine over time (single series: the title names it, no legend). */
export function MetricChart({
  metric,
  points,
  limit,
}: {
  metric: MetricKey;
  points: SeriesPoint[];
  limit?: Limit;
}) {
  const meta = METRIC_META[metric];
  const latest = points.length ? points[points.length - 1][metric] : null;

  return (
    <figure className="rounded-lg border border-border bg-card/70 p-3">
      <figcaption className="mb-2 flex items-baseline justify-between gap-2">
        <span className="text-xs font-medium text-muted-foreground">
          {meta.label} <span className="font-mono text-[10px]">({meta.unit})</span>
        </span>
        <span className="font-mono text-sm font-semibold tabular-nums">
          {formatMetric(metric, latest)}
        </span>
      </figcaption>
      <div className="h-36">
        {points.length < 2 ? (
          <div className="grid h-full place-items-center text-xs text-muted-foreground">
            Waiting for readings…
          </div>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={points} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke="var(--border)" />
              <XAxis
                dataKey="t"
                type="number"
                scale="time"
                domain={["dataMin", "dataMax"]}
                tickFormatter={(t: number) => timeFmt.format(t)}
                tick={{ fill: "var(--muted-foreground)", fontSize: 10 }}
                tickLine={false}
                axisLine={{ stroke: "var(--border)" }}
                minTickGap={40}
              />
              <YAxis
                width={44}
                domain={["auto", "auto"]}
                tick={{ fill: "var(--muted-foreground)", fontSize: 10 }}
                tickLine={false}
                axisLine={false}
                tickFormatter={(v: number) => Number(v.toPrecision(3)).toString()}
              />
              {limitLines(limit).map((l) => (
                <ReferenceLine
                  key={`${l.kind}-${l.side}`}
                  y={l.value}
                  stroke={LIMIT_COLOR[l.kind]}
                  strokeDasharray="4 4"
                  strokeWidth={1}
                  // Warning limits stay in view to show headroom; alarm lines appear only
                  // when the data gets near them, so normal readings aren't flattened.
                  ifOverflow={l.kind === "warning" ? "extendDomain" : "discard"}
                  label={{
                    value: l.kind === "warning" ? "warn" : "alarm",
                    // High-side labels sit below their line, low-side above, so neither
                    // collides with the axis.
                    position: l.side === "high" ? "insideTopRight" : "insideBottomRight",
                    fill: "var(--muted-foreground)",
                    fontSize: 9,
                  }}
                />
              ))}
              <Tooltip
                content={<ChartTooltip metric={metric} />}
                cursor={{ stroke: "var(--muted-foreground)", strokeWidth: 1 }}
                isAnimationActive={false}
              />
              <Line
                dataKey={metric}
                type="linear"
                stroke={SERIES_COLOR}
                strokeWidth={2}
                dot={false}
                activeDot={{ r: 4, stroke: "var(--card)", strokeWidth: 2 }}
                isAnimationActive={false}
                connectNulls={false}
              />
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>
    </figure>
  );
}
