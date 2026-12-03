"use client";

import { Download, FlaskConical, Info } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import {
  downloadCsv,
  SOURCE_LABEL,
  type CsvKind,
  type DataSource,
  type Level,
} from "@/lib/analytics";
import { cn } from "@/lib/utils";

export function Tile({
  label,
  value,
  detail,
  tone,
  icon,
}: {
  label: string;
  value: ReactNode;
  detail?: ReactNode;
  tone?: "critical" | "warning";
  icon?: ReactNode;
}) {
  return (
    <div className="rounded-lg border border-border bg-card/60 p-3">
      <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
        {icon}
        {label}
      </p>
      <p
        className={cn(
          "mt-1 font-mono text-xl font-semibold tabular-nums",
          tone === "critical" && "text-destructive",
          tone === "warning" && "text-warning",
        )}
      >
        {value}
      </p>
      {detail && <p className="mt-0.5 text-[11px] text-muted-foreground">{detail}</p>}
    </div>
  );
}

export function SourceChip({ source }: { source: DataSource }) {
  return (
    <span
      className="inline-flex items-center gap-1 rounded-md border border-border px-1.5 py-0.5 text-[11px] text-muted-foreground"
      title={
        source === "real"
          ? "Measured from connected equipment"
          : source === "none"
            ? "No telemetry in this range"
            : "Includes readings from the built-in simulator"
      }
    >
      {(source === "simulated" || source === "mixed") && (
        <FlaskConical className="size-3" aria-hidden />
      )}
      {SOURCE_LABEL[source]}
    </span>
  );
}

export function LevelChip({ label, level }: { label: string; level: Level }) {
  const dots = level === "high" ? 3 : level === "medium" ? 2 : 1;
  return (
    <span
      className="inline-flex items-center gap-1 rounded-md border border-border px-1.5 py-0.5 text-[11px] text-muted-foreground"
      title={`${label}: ${level}`}
    >
      {label}
      <span className="flex gap-0.5" aria-hidden>
        {[1, 2, 3].map((i) => (
          <span
            key={i}
            className={cn("size-1.5 rounded-full", i <= dots ? "bg-foreground/80" : "bg-border")}
          />
        ))}
      </span>
      <span className="sr-only">{level}</span>
    </span>
  );
}

/** A titled chart frame. A single-series chart is named by its title; multi-series charts
 * pass a legend. */
export function ChartCard({
  title,
  subtitle,
  legend,
  children,
  className,
}: {
  title: string;
  subtitle?: ReactNode;
  legend?: { label: string; color: string; dash?: boolean }[];
  children: ReactNode;
  className?: string;
}) {
  return (
    <figure className={cn("rounded-lg border border-border bg-card/60 p-4", className)}>
      <figcaption className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-sm font-semibold">{title}</p>
          {subtitle && <p className="text-[11px] text-muted-foreground">{subtitle}</p>}
        </div>
        {legend && legend.length > 1 && (
          <ul className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
            {legend.map((l) => (
              <li key={l.label} className="flex items-center gap-1.5">
                <span
                  className="h-0.5 w-3 rounded-full"
                  style={{
                    background: l.dash
                      ? `repeating-linear-gradient(90deg, ${l.color} 0 3px, transparent 3px 5px)`
                      : l.color,
                    height: l.dash ? 2 : 8,
                    width: l.dash ? 12 : 8,
                    borderRadius: l.dash ? 1 : 2,
                  }}
                  aria-hidden
                />
                {l.label}
              </li>
            ))}
          </ul>
        )}
      </figcaption>
      {children}
    </figure>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="grid h-40 place-items-center rounded-md border border-dashed border-border px-4 text-center text-xs text-muted-foreground">
      {children}
    </div>
  );
}

export function Assumptions({ items, title = "How these figures are calculated" }: { items: string[]; title?: string }) {
  if (!items.length) return null;
  return (
    <details className="rounded-lg border border-border bg-card/40 p-3 text-xs">
      <summary className="flex cursor-pointer items-center gap-1.5 font-medium text-muted-foreground">
        <Info className="size-3.5" aria-hidden />
        {title}
      </summary>
      <ul className="mt-2 list-disc space-y-1 pl-5 text-muted-foreground">
        {items.map((a) => (
          <li key={a}>{a}</li>
        ))}
      </ul>
    </details>
  );
}

export function CsvButton({
  kind,
  params,
  label = "CSV",
}: {
  kind: CsvKind;
  params: Record<string, string | string[] | undefined>;
  label?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <span className="inline-flex items-center gap-2">
      <Button
        size="sm"
        variant="outline"
        disabled={busy}
        onClick={() => {
          setBusy(true);
          setError(null);
          downloadCsv(kind, params)
            .catch((e: unknown) => setError(e instanceof Error ? e.message : "Export failed"))
            .finally(() => setBusy(false));
        }}
      >
        <Download aria-hidden />
        {busy ? "Exporting…" : label}
      </Button>
      {error && (
        <span role="alert" className="text-[11px] text-destructive">
          {error}
        </span>
      )}
    </span>
  );
}

/** Recharts tooltip shell in the app's popover style. */
export function TooltipBox({ title, rows }: { title: string; rows: { label: string; value: string; color?: string }[] }) {
  return (
    <div className="min-w-36 rounded-md border border-border bg-popover px-2.5 py-1.5 text-xs shadow-lg">
      <p className="mb-1 font-mono text-[11px] text-muted-foreground">{title}</p>
      {rows.map((r) => (
        <p key={r.label} className="flex items-center justify-between gap-3">
          <span className="flex items-center gap-1.5 text-muted-foreground">
            {r.color && <span className="size-2 rounded-sm" style={{ background: r.color }} aria-hidden />}
            {r.label}
          </span>
          <span className="font-mono tabular-nums">{r.value}</span>
        </p>
      ))}
    </div>
  );
}

export const AXIS_TICK = { fill: "var(--muted-foreground)", fontSize: 10 } as const;
