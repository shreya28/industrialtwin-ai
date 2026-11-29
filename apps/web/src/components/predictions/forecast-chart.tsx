"use client";

import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import type { ForecastPoint } from "@/lib/api";
import { type ForecastRow, forecastRows } from "@/lib/predictions";

// Validated with the dataviz palette checker on the dark card surface (#111b30):
// blue = measured, magenta = model forecast (also dashed, so not colour alone).
const ACTUAL_COLOR = "#3987e5";
const FORECAST_COLOR = "#d55181";

const timeFmt = new Intl.DateTimeFormat(undefined, {
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

function fmt(v: number | undefined, unit: string) {
  return v === undefined ? "—" : `${Number(v.toPrecision(3))} ${unit}`;
}

function ChartTooltip({
  active,
  payload,
  unit,
}: {
  active?: boolean;
  payload?: { payload?: ForecastRow }[];
  unit: string;
}) {
  const row = payload?.[0]?.payload;
  if (!active || !row) return null;
  return (
    <div className="space-y-0.5 rounded-md border border-border bg-popover px-2.5 py-1.5 text-xs shadow-lg">
      <p className="font-mono text-muted-foreground">{timeFmt.format(row.t)}</p>
      {row.actual !== undefined && <p>Measured: {fmt(row.actual, unit)}</p>}
      {row.predicted !== undefined && row.actual === undefined && (
        <>
          <p>Forecast: {fmt(row.predicted, unit)}</p>
          {row.band && (
            <p className="text-muted-foreground">
              80% band: {fmt(row.band[0], unit)} – {fmt(row.band[1], unit)}
            </p>
          )}
        </>
      )}
    </div>
  );
}

function LegendKey({ color, label, dashed }: { color: string; label: string; dashed?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <svg width="18" height="6" aria-hidden>
        <line
          x1="0"
          y1="3"
          x2="18"
          y2="3"
          stroke={color}
          strokeWidth="2"
          strokeDasharray={dashed ? "4 3" : undefined}
        />
      </svg>
      {label}
    </span>
  );
}

/** Measured values followed by the model's forecast with its 80% band. */
export function ForecastChart({
  title,
  unit,
  actual,
  forecast,
  height = 180,
}: {
  title: string;
  unit: string;
  actual: { t: number; value: number | null }[];
  forecast: ForecastPoint[];
  height?: number;
}) {
  const rows = forecastRows(actual, forecast);
  const next = forecast.at(-1);
  return (
    <figure className="rounded-lg border border-border bg-card/70 p-3">
      <figcaption className="mb-2 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <span className="text-xs font-medium text-muted-foreground">
          {title} <span className="font-mono text-[10px]">({unit})</span>
        </span>
        {next && (
          <span className="font-mono text-sm font-semibold tabular-nums">
            +{next.horizon_min} min: {fmt(next.value, unit)}
          </span>
        )}
      </figcaption>
      <div className="mb-1 flex flex-wrap gap-3 text-[11px] text-muted-foreground">
        <LegendKey color={ACTUAL_COLOR} label="Measured" />
        <LegendKey color={FORECAST_COLOR} label="Forecast (80% band)" dashed />
      </div>
      <div style={{ height }}>
        {rows.length < 2 ? (
          <div className="grid h-full place-items-center text-xs text-muted-foreground">
            Not enough data yet
          </div>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={rows} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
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
              <Tooltip
                content={<ChartTooltip unit={unit} />}
                cursor={{ stroke: "var(--muted-foreground)", strokeWidth: 1 }}
                isAnimationActive={false}
              />
              <Area
                dataKey="band"
                stroke="none"
                fill={FORECAST_COLOR}
                fillOpacity={0.18}
                isAnimationActive={false}
                connectNulls
                activeDot={false}
              />
              <Line
                dataKey="actual"
                stroke={ACTUAL_COLOR}
                strokeWidth={2}
                dot={false}
                isAnimationActive={false}
                connectNulls={false}
              />
              <Line
                dataKey="predicted"
                stroke={FORECAST_COLOR}
                strokeWidth={2}
                strokeDasharray="5 4"
                dot={{ r: 3, fill: FORECAST_COLOR, stroke: "var(--card)", strokeWidth: 2 }}
                isAnimationActive={false}
                connectNulls
              />
            </ComposedChart>
          </ResponsiveContainer>
        )}
      </div>
    </figure>
  );
}
