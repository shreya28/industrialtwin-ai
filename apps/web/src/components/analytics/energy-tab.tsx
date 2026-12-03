"use client";

import { Gauge, Zap } from "lucide-react";
import { useMemo } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import {
  AXIS_TICK,
  Assumptions,
  ChartCard,
  Empty,
  SourceChip,
  Tile,
  TooltipBox,
} from "@/components/analytics/shared";
import {
  OTHER_COLOR,
  SERIES_COLORS,
  fmtNum,
  periodLabel,
  siteColors,
  stackBySite,
  type EnergyReport,
  type StackRow,
} from "@/lib/analytics";
import { formatDate } from "@/lib/operations";

type TipProps = {
  active?: boolean;
  payload?: { dataKey?: string | number; value?: number; color?: string; payload?: StackRow }[];
  multi?: boolean;
  label?: (iso: string) => string;
};

function PeriodTip({ active, payload, multi, label = (s) => s }: TipProps) {
  const row = payload?.[0]?.payload;
  if (!active || !payload || !row) return null;
  return (
    <TooltipBox
      title={`${label(row.start)} → ${label(row.end)}`}
      rows={[
        ...(multi
          ? [...payload].reverse().map((p) => ({
              label: String(p.dataKey),
              value: fmtNum(Number(p.value ?? 0), 2, " kWh"),
              color: p.color,
            }))
          : []),
        { label: "Total", value: fmtNum(row.total, 2, " kWh") },
      ]}
    />
  );
}

export function EnergyTab({
  report,
  onSite,
  onMachine,
}: {
  report: EnergyReport;
  onSite: (id: string) => void;
  onMachine: (id: string) => void;
}) {
  const { scope, totals } = report;
  const stack = useMemo(() => stackBySite(report), [report]);
  const colors = useMemo(() => siteColors(report.by_site.map((s) => s.code)), [report]);
  const colorOf = (k: string) => (k === "Other" ? OTHER_COLOR : (colors.get(k) ?? SERIES_COLORS[0]));
  const multi = stack.keys.length > 1;
  const label = (iso: string) => periodLabel(iso, scope.granularity, scope.timezone);
  const hasEnergy = totals.energy_kwh > 0;
  const profile = report.hourly_profile.filter((h) => h.avg_power_kw !== null);

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Tile
          icon={<Zap className="size-3.5" aria-hidden />}
          label="Energy"
          value={fmtNum(totals.energy_kwh, 1, " kWh")}
          detail={<SourceChip source={totals.data_source} />}
        />
        <Tile
          icon={<Gauge className="size-3.5" aria-hidden />}
          label="Average power"
          value={fmtNum(totals.avg_power_kw, 1, " kW")}
          detail="Fleet sum ÷ minutes with power"
        />
        <Tile label="Peak (1-minute average)" value={fmtNum(totals.peak_power_kw, 1, " kW")} detail="Highest single machine" />
        <Tile
          label="Data coverage"
          value={fmtNum(totals.coverage_pct, 0, "%")}
          detail="Minutes with a power reading"
          tone={totals.coverage_pct !== null && totals.coverage_pct < 80 ? "warning" : undefined}
        />
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <ChartCard
          className="xl:col-span-2"
          title={`Energy per ${scope.granularity}`}
          subtitle={`kWh · periods in ${scope.timezone}`}
          legend={multi ? stack.keys.map((k) => ({ label: k, color: colorOf(k) })) : undefined}
        >
          {!hasEnergy ? (
            <Empty>No power readings in this range for the selected machines.</Empty>
          ) : (
            <div className="h-64" role="img" aria-label={`Energy per ${scope.granularity}`}>
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={stack.rows} margin={{ top: 4, right: 4, bottom: 0, left: 0 }} barCategoryGap="20%">
                  <CartesianGrid vertical={false} stroke="var(--border)" />
                  <XAxis
                    dataKey="start"
                    tickFormatter={label}
                    tick={AXIS_TICK}
                    tickLine={false}
                    axisLine={{ stroke: "var(--border)" }}
                    minTickGap={24}
                  />
                  <YAxis width={48} tick={AXIS_TICK} tickLine={false} axisLine={false} />
                  <Tooltip content={<PeriodTip multi={multi} label={label} />} cursor={{ fill: "var(--secondary)", opacity: 0.4 }} isAnimationActive={false} />
                  {stack.keys.map((k, i) => (
                    <Bar
                      key={k}
                      dataKey={k}
                      stackId="energy"
                      fill={colorOf(k)}
                      stroke="var(--card)"
                      strokeWidth={multi ? 1 : 0}
                      radius={i === stack.keys.length - 1 ? [4, 4, 0, 0] : 0}
                      isAnimationActive={false}
                    />
                  ))}
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartCard>

        <ChartCard title="Load profile" subtitle={`Average kW by hour of day (${scope.timezone})`}>
          {!profile.length ? (
            <Empty>No power readings yet.</Empty>
          ) : (
            <div className="h-64" role="img" aria-label="Average power by hour of day">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={report.hourly_profile} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
                  <CartesianGrid vertical={false} stroke="var(--border)" />
                  <XAxis dataKey="hour" tick={AXIS_TICK} tickLine={false} axisLine={{ stroke: "var(--border)" }} interval={3} />
                  <YAxis width={40} tick={AXIS_TICK} tickLine={false} axisLine={false} />
                  <Tooltip
                    cursor={{ fill: "var(--secondary)", opacity: 0.4 }}
                    isAnimationActive={false}
                    content={({ active, payload }) => {
                      const p = payload?.[0]?.payload as EnergyReport["hourly_profile"][number] | undefined;
                      if (!active || !p) return null;
                      return (
                        <TooltipBox
                          title={`${String(p.hour).padStart(2, "0")}:00–${String(p.hour).padStart(2, "0")}:59`}
                          rows={[
                            { label: "Average", value: fmtNum(p.avg_power_kw, 2, " kW") },
                            { label: "Energy", value: fmtNum(p.energy_kwh, 2, " kWh") },
                          ]}
                        />
                      );
                    }}
                  />
                  <Bar dataKey="avg_power_kw" fill={SERIES_COLORS[0]} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
          {report.peak_hours.length > 0 && (
            <div className="mt-3 border-t border-border pt-2">
              <p className="mb-1 text-[11px] font-medium text-muted-foreground">Peak hours</p>
              <ol className="space-y-0.5 text-xs">
                {report.peak_hours.map((p) => (
                  <li key={p.start} className="flex justify-between gap-2">
                    <span className="text-muted-foreground">{formatDate(p.start)}</span>
                    <span className="font-mono tabular-nums">{fmtNum(p.energy_kwh, 2, " kWh")}</span>
                  </li>
                ))}
              </ol>
            </div>
          )}
        </ChartCard>
      </div>

      {report.by_site.length > 1 && (
        <section className="rounded-lg border border-border bg-card/60">
          <h2 className="border-b border-border px-4 py-3 text-sm font-semibold">Sites</h2>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] text-left text-xs">
              <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
                <tr>
                  <th className="px-3 py-2 font-medium">Site</th>
                  <th className="px-3 py-2 text-right font-medium">Machines</th>
                  <th className="px-3 py-2 text-right font-medium">Energy</th>
                  <th className="px-3 py-2 text-right font-medium">Share</th>
                  <th className="px-3 py-2 text-right font-medium">Avg power</th>
                  <th className="px-3 py-2 text-right font-medium">Coverage</th>
                  <th className="px-3 py-2 font-medium">Data</th>
                </tr>
              </thead>
              <tbody>
                {report.by_site.map((s) => (
                  <tr key={s.id} className="border-t border-border hover:bg-secondary/30">
                    <td className="px-3 py-2">
                      <button
                        type="button"
                        className="flex items-center gap-2 text-left font-medium hover:underline"
                        onClick={() => onSite(s.id)}
                      >
                        <span className="size-2 rounded-sm" style={{ background: colorOf(stack.keys.includes(s.code) ? s.code : "Other") }} aria-hidden />
                        {s.name} <span className="text-muted-foreground">· {s.code}</span>
                      </button>
                    </td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums">{s.machines}</td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(s.energy_kwh, 1, " kWh")}</td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(s.share_pct, 1, "%")}</td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(s.avg_power_kw, 1, " kW")}</td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(s.coverage_pct, 0, "%")}</td>
                    <td className="px-3 py-2"><SourceChip source={s.data_source} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section className="rounded-lg border border-border bg-card/60">
        <div className="border-b border-border px-4 py-3">
          <h2 className="text-sm font-semibold">Machines by energy</h2>
          <p className="text-[11px] text-muted-foreground">
            kWh per running hour compares machines at work; % of rated uses the nameplate power where set.
          </p>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[880px] text-left text-xs">
            <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Machine</th>
                <th className="px-3 py-2 font-medium">Site</th>
                <th className="px-3 py-2 text-right font-medium">Energy</th>
                <th className="px-3 py-2 text-right font-medium">Share</th>
                <th className="px-3 py-2 text-right font-medium">Avg power</th>
                <th className="px-3 py-2 text-right font-medium">% of rated</th>
                <th className="px-3 py-2 text-right font-medium">kWh / run-h</th>
                <th className="px-3 py-2 text-right font-medium">Load</th>
                <th className="px-3 py-2 text-right font-medium">Coverage</th>
                <th className="px-3 py-2 font-medium">Data</th>
              </tr>
            </thead>
            <tbody>
              {report.by_machine.map((m) => (
                <tr key={m.machine_id} className="border-t border-border hover:bg-secondary/30">
                  <td className="px-3 py-2">
                    <button type="button" className="text-left font-medium hover:underline" onClick={() => onMachine(m.machine_id)}>
                      {m.tag}
                    </button>
                    <span className="ml-1.5 text-muted-foreground">{m.machine_type}</span>
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">{m.site_code}</td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(m.energy_kwh, 1, " kWh")}</td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(m.share_pct, 1, "%")}</td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(m.avg_power_kw, 1, " kW")}</td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(m.avg_power_pct_of_rated, 0, "%")}</td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(m.kwh_per_running_hour, 2)}</td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(m.load_pct, 0, "%")}</td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(m.coverage_pct, 0, "%")}</td>
                  <td className="px-3 py-2"><SourceChip source={m.data_source} /></td>
                </tr>
              ))}
              {report.by_machine.length === 0 && (
                <tr>
                  <td colSpan={10} className="px-3 py-6 text-center text-muted-foreground">
                    No machines match these filters.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <Assumptions items={report.assumptions} />
    </div>
  );
}
