"use client";

import { FlaskConical, ShieldOff } from "lucide-react";
import type { ReactNode } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { cn } from "@/lib/utils";

/** Shown on every simulation surface: results are simulated, control is disabled. */
export function SimulatedBanner({ className }: { className?: string }) {
  return (
    <div
      role="note"
      className={cn(
        "flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border border-dashed border-accent/50 bg-accent/5 px-3 py-2 text-xs",
        className,
      )}
    >
      <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
        <FlaskConical className="size-3.5 text-accent" aria-hidden />
        Simulated on the digital twin
      </span>
      <span className="inline-flex items-center gap-1.5 text-muted-foreground">
        <ShieldOff className="size-3.5" aria-hidden />
        Physical machine control disabled — nothing is sent to any machine
      </span>
    </div>
  );
}

export function SimTag() {
  return (
    <span className="rounded border border-accent/50 px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wider text-accent">
      Simulated
    </span>
  );
}

export function Panel({
  title,
  description,
  action,
  children,
  className,
}: {
  title: string;
  description?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      aria-label={title}
      className={cn("rounded-lg border border-border bg-card/70 p-4", className)}
    >
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold">{title}</h3>
          {description && (
            <p className="mt-0.5 text-[11px] text-muted-foreground">{description}</p>
          )}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

export function LegendKey({
  color,
  label,
  dash,
}: {
  color: string;
  label: string;
  dash?: string;
}) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <svg width="18" height="6" aria-hidden>
        <line x1="0" y1="3" x2="18" y2="3" stroke={color} strokeWidth="2" strokeDasharray={dash} />
      </svg>
      {label}
    </span>
  );
}

export function Slider({
  id,
  label,
  value,
  min,
  max,
  step = 1,
  unit,
  onChange,
  disabled,
  hint,
}: {
  id: string;
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  unit: string;
  onChange: (v: number) => void;
  disabled?: boolean;
  hint?: string;
}) {
  return (
    <div className="space-y-1">
      <div className="flex items-baseline justify-between gap-2">
        <label htmlFor={id} className="text-xs font-medium">
          {label}
        </label>
        <span className="font-mono text-xs tabular-nums">
          {value} {unit}
        </span>
      </div>
      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(Number(e.target.value))}
        className="w-full accent-[var(--accent)] disabled:opacity-40"
      />
      {hint && <p className="text-[10px] text-muted-foreground">{hint}</p>}
    </div>
  );
}

export const inputClass =
  "w-full rounded-md border border-border bg-background/60 px-2 py-1.5 text-xs focus:outline-none focus:ring-1 focus:ring-accent";

export function PrimaryButton({
  children,
  onClick,
  disabled,
}: {
  children: ReactNode;
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50"
    >
      {children}
    </button>
  );
}

export function ErrorNote({ message }: { message: string }) {
  return (
    <p role="alert" className="rounded-md border border-[#d03b3b]/50 px-3 py-2 text-xs text-[#f08a8a]">
      {message}
    </p>
  );
}

export type LineSpec = { key: string; label: string; color: string; dash?: string };

/** Several series over simulated minutes on one axis (same unit), with a hover tooltip. */
export function MinuteChart({
  title,
  unit,
  rows,
  lines,
  height = 170,
  xLabel = "min",
}: {
  title: string;
  unit: string;
  rows: Record<string, number | undefined>[];
  lines: LineSpec[];
  height?: number;
  xLabel?: string;
}) {
  const fmt = (v: number) => Number(v.toPrecision(4)).toString();
  return (
    <figure className="rounded-lg border border-border bg-card/70 p-3">
      <figcaption className="mb-1 text-xs font-medium text-muted-foreground">
        {title} <span className="font-mono text-[10px]">({unit})</span>
      </figcaption>
      <div className="mb-1 flex flex-wrap gap-3 text-[11px] text-muted-foreground">
        {lines.map((l) => (
          <LegendKey key={l.key} color={l.color} label={l.label} dash={l.dash} />
        ))}
      </div>
      <div style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={rows} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--border)" />
            <XAxis
              dataKey="minute"
              type="number"
              domain={["dataMin", "dataMax"]}
              tick={{ fill: "var(--muted-foreground)", fontSize: 10 }}
              tickLine={false}
              axisLine={{ stroke: "var(--border)" }}
              tickFormatter={(m: number) => String(m)}
              minTickGap={30}
            />
            <YAxis
              width={44}
              domain={["auto", "auto"]}
              tick={{ fill: "var(--muted-foreground)", fontSize: 10 }}
              tickLine={false}
              axisLine={false}
              tickFormatter={fmt}
            />
            <Tooltip
              isAnimationActive={false}
              cursor={{ stroke: "var(--muted-foreground)", strokeWidth: 1 }}
              contentStyle={{
                background: "var(--popover)",
                border: "1px solid var(--border)",
                borderRadius: 6,
                fontSize: 11,
              }}
              labelStyle={{ color: "var(--muted-foreground)" }}
              itemStyle={{ color: "var(--foreground)" }}
              labelFormatter={(m) => `${xLabel} ${m}`}
              formatter={(v, name) => [`${fmt(Number(v))} ${unit}`, String(name)]}
            />
            {lines.map((l) => (
              <Line
                key={l.key}
                dataKey={l.key}
                name={l.label}
                stroke={l.color}
                strokeWidth={2}
                strokeDasharray={l.dash}
                dot={false}
                isAnimationActive={false}
                connectNulls
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
    </figure>
  );
}
