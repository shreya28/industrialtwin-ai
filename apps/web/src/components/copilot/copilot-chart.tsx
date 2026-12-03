"use client";

import Link from "next/link";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { AXIS_TICK, ChartCard, TooltipBox } from "@/components/analytics/shared";
import { SERIES_COLORS, fmtNum } from "@/lib/analytics";
import { safeLink, type ChartSpec } from "@/lib/copilot";

function chartLabel(spec: ChartSpec, x: string): string {
  if (spec.group_by !== "period") return x;
  const d = new Date(x);
  if (Number.isNaN(d.getTime())) return x;
  return spec.granularity === "hour"
    ? d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit" })
    : d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function ChartTip({
  active,
  payload,
  label,
  unit,
}: {
  active?: boolean;
  payload?: readonly { payload?: { label: string; value: number | null } }[];
  label: string;
  unit: string;
}) {
  const row = payload?.[0]?.payload;
  if (!active || !row) return null;
  return (
    <TooltipBox
      title={row.label}
      rows={[{ label, value: row.value === null ? "no data" : fmtNum(row.value, 2, unit) }]}
    />
  );
}

export function CopilotChart({ spec }: { spec: ChartSpec }) {
  const rows = spec.rows.map((r) => ({ ...r, label: chartLabel(spec, r.x) }));
  const unit = spec.unit ? ` ${spec.unit}` : "";
  const hasData = rows.some((r) => r.value !== null);
  const color = SERIES_COLORS[0];
  return (
    <ChartCard
      title={`${spec.label}${unit ? ` (${spec.unit})` : ""} by ${spec.group_by}`}
      subtitle={
        <>
          From the analytics endpoints · {spec.granularity} periods in {spec.timezone}
          {spec.data_source && spec.data_source !== "real" ? ` · data source: ${spec.data_source}` : ""}
          {safeLink(spec.link) && (
            <>
              {" · "}
              <Link href={safeLink(spec.link)!} className="text-accent hover:underline">
                Open in Analytics
              </Link>
            </>
          )}
        </>
      }
    >
      {hasData ? (
        <div className="h-52 w-full">
          <ResponsiveContainer width="100%" height="100%">
            {spec.kind === "line" ? (
              <LineChart data={rows} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--border)" />
                <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={{ stroke: "var(--border)" }} minTickGap={16} />
                <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} width={44} />
                <Tooltip content={<ChartTip label={spec.label} unit={unit} />} isAnimationActive={false} />
                <Line dataKey="value" stroke={color} strokeWidth={2} dot={rows.length < 30 ? { r: 3 } : false} connectNulls={false} isAnimationActive={false} />
              </LineChart>
            ) : (
              <BarChart data={rows} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--border)" />
                <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={{ stroke: "var(--border)" }} minTickGap={8} />
                <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} width={44} />
                <Tooltip content={<ChartTip label={spec.label} unit={unit} />} cursor={{ fill: "var(--secondary)", opacity: 0.4 }} isAnimationActive={false} />
                <Bar dataKey="value" fill={color} radius={[4, 4, 0, 0]} maxBarSize={48} isAnimationActive={false} />
              </BarChart>
            )}
          </ResponsiveContainer>
        </div>
      ) : (
        <p className="py-6 text-center text-xs text-muted-foreground">No data in this range.</p>
      )}
      <details className="mt-2 text-[11px] text-muted-foreground">
        <summary className="cursor-pointer hover:text-foreground">Table</summary>
        <table className="mt-1 w-full text-left">
          <thead>
            <tr>
              <th className="py-0.5 font-medium">{spec.group_by}</th>
              <th className="py-0.5 text-right font-medium">
                {spec.label}
                {unit}
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.x} className="border-t border-border/60">
                <td className="py-0.5">{r.label}</td>
                <td className="py-0.5 text-right font-mono tabular-nums">
                  {r.value === null ? "—" : fmtNum(r.value, 2)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </ChartCard>
  );
}
