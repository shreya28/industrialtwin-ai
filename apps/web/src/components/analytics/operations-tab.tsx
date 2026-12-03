"use client";

import { Activity, Clock, Timer, Wrench } from "lucide-react";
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

import { Pager } from "@/components/operations/shared";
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
  SERIES_COLORS,
  fmtNum,
  periodLabel,
  type OperationsReport,
  type OpsPeriod,
} from "@/lib/analytics";

const AVAIL_COLOR = SERIES_COLORS[0];
const UTIL_COLOR = SERIES_COLORS[1];

type Tip = {
  active?: boolean;
  payload?: { payload?: OpsPeriod }[];
  label?: (iso: string) => string;
};

function RateTip({ active, payload, label = (s) => s }: Tip) {
  const p = payload?.[0]?.payload;
  if (!active || !p) return null;
  return (
    <TooltipBox
      title={label(p.start)}
      rows={[
        { label: "Availability", value: fmtNum(p.availability_pct, 1, "%"), color: AVAIL_COLOR },
        { label: "Utilisation", value: fmtNum(p.utilization_pct, 1, "%"), color: UTIL_COLOR },
      ]}
    />
  );
}

function DowntimeTip({ active, payload, label = (s) => s }: Tip) {
  const p = payload?.[0]?.payload;
  if (!active || !p) return null;
  return (
    <TooltipBox
      title={label(p.start)}
      rows={[
        { label: "Downtime", value: fmtNum(p.downtime_hours, 2, " h") },
        { label: "Warning/critical", value: fmtNum(p.abnormal_hours, 2, " h") },
        { label: "Failures", value: String(p.failures) },
        { label: "Work orders done", value: String(p.work_orders_completed) },
      ]}
    />
  );
}

function HealthTip({ active, payload, label = (s) => s }: Tip) {
  const p = payload?.[0]?.payload;
  if (!active || !p) return null;
  return (
    <TooltipBox
      title={label(p.start)}
      rows={[
        { label: "Mean degradation", value: fmtNum(p.avg_degradation, 3) },
        { label: "Simulator health", value: fmtNum(p.avg_health_pct, 1, "%") },
      ]}
    />
  );
}

export function OperationsTab({
  report,
  onMachine,
  onPage,
}: {
  report: OperationsReport;
  onMachine: (id: string) => void;
  onPage: (offset: number) => void;
}) {
  const { scope, totals: t, reliability: rel } = report;
  const label = (iso: string) => periodLabel(iso, scope.granularity, scope.timezone);
  const hasRates = report.series.some((p) => p.availability_pct !== null);
  const hasHealth = report.series.some((p) => p.avg_degradation !== null);

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
        <Tile
          icon={<Activity className="size-3.5" aria-hidden />}
          label="Availability"
          value={fmtNum(t.availability_pct, 1, "%")}
          detail={<SourceChip source={t.data_source} />}
        />
        <Tile label="Utilisation" value={fmtNum(t.utilization_pct, 1, "%")} detail="Running ÷ reporting time" />
        <Tile
          icon={<Clock className="size-3.5" aria-hidden />}
          label="Downtime"
          value={fmtNum(t.downtime_hours, 1, " h")}
          detail={`of ${fmtNum(t.observed_hours, 1, " h")} observed`}
        />
        <Tile
          label="Outside limits"
          value={fmtNum(t.abnormal_hours, 1, " h")}
          detail="Warning or critical state"
          tone={t.abnormal_hours > 0 ? "warning" : undefined}
        />
        <Tile label="Failures" value={rel.failures} detail={`${rel.incidents_opened} incidents opened`} />
        <Tile
          icon={<Timer className="size-3.5" aria-hidden />}
          label="MTBF"
          value={rel.mtbf_hours === null ? "—" : fmtNum(rel.mtbf_hours, 1, " h")}
          detail={rel.mtbf_note ?? "Running hours ÷ failures"}
        />
        <Tile
          label="MTTR"
          value={rel.mttr_hours === null ? "—" : fmtNum(rel.mttr_hours, 1, " h")}
          detail={rel.mttr_note ?? "Incident opened → resolved"}
        />
        <Tile
          icon={<Wrench className="size-3.5" aria-hidden />}
          label="Open work orders"
          value={rel.open_work_orders}
          detail={`${rel.overdue_work_orders} overdue · ${rel.work_orders_completed} completed`}
          tone={rel.overdue_work_orders > 0 ? "warning" : undefined}
        />
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <ChartCard
          title="Availability and utilisation"
          subtitle={`% per ${scope.granularity}`}
          legend={[
            { label: "Availability", color: AVAIL_COLOR },
            { label: "Utilisation", color: UTIL_COLOR },
          ]}
        >
          {!hasRates ? (
            <Empty>No observed time in this range yet.</Empty>
          ) : (
            <div className="h-60" role="img" aria-label="Availability and utilisation over time">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={report.series} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
                  <CartesianGrid vertical={false} stroke="var(--border)" />
                  <XAxis dataKey="start" tickFormatter={label} tick={AXIS_TICK} tickLine={false} axisLine={{ stroke: "var(--border)" }} minTickGap={24} />
                  <YAxis width={36} domain={[0, 100]} tick={AXIS_TICK} tickLine={false} axisLine={false} />
                  <Tooltip content={<RateTip label={label} />} isAnimationActive={false} cursor={{ stroke: "var(--muted-foreground)", strokeWidth: 1 }} />
                  <Line dataKey="availability_pct" stroke={AVAIL_COLOR} strokeWidth={2} dot={false} activeDot={{ r: 4, stroke: "var(--card)", strokeWidth: 2 }} isAnimationActive={false} connectNulls={false} />
                  <Line dataKey="utilization_pct" stroke={UTIL_COLOR} strokeWidth={2} dot={false} activeDot={{ r: 4, stroke: "var(--card)", strokeWidth: 2 }} isAnimationActive={false} connectNulls={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartCard>

        <ChartCard title="Downtime" subtitle={`Hours without telemetry per ${scope.granularity}`}>
          {!hasRates ? (
            <Empty>No observed time in this range yet.</Empty>
          ) : (
            <div className="h-60" role="img" aria-label="Downtime hours over time">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={report.series} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
                  <CartesianGrid vertical={false} stroke="var(--border)" />
                  <XAxis dataKey="start" tickFormatter={label} tick={AXIS_TICK} tickLine={false} axisLine={{ stroke: "var(--border)" }} minTickGap={24} />
                  <YAxis width={36} tick={AXIS_TICK} tickLine={false} axisLine={false} />
                  <Tooltip content={<DowntimeTip label={label} />} cursor={{ fill: "var(--secondary)", opacity: 0.4 }} isAnimationActive={false} />
                  <Bar dataKey="downtime_hours" fill={SERIES_COLORS[0]} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartCard>

        <ChartCard
          className="xl:col-span-2"
          title="Degradation trend"
          subtitle="Mean predicted degradation (0 = new, 1 = worn) from the predictive-maintenance model"
        >
          {!hasHealth ? (
            <Empty>No predictions in this range for the selected machines.</Empty>
          ) : (
            <div className="h-48" role="img" aria-label="Mean degradation over time">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={report.series} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
                  <CartesianGrid vertical={false} stroke="var(--border)" />
                  <XAxis dataKey="start" tickFormatter={label} tick={AXIS_TICK} tickLine={false} axisLine={{ stroke: "var(--border)" }} minTickGap={24} />
                  <YAxis width={40} domain={[0, "auto"]} tick={AXIS_TICK} tickLine={false} axisLine={false} />
                  <Tooltip content={<HealthTip label={label} />} isAnimationActive={false} cursor={{ stroke: "var(--muted-foreground)", strokeWidth: 1 }} />
                  <Line dataKey="avg_degradation" stroke={SERIES_COLORS[0]} strokeWidth={2} dot={{ r: 3, stroke: "var(--card)", strokeWidth: 1 }} isAnimationActive={false} connectNulls />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </ChartCard>
      </div>

      <section className="rounded-lg border border-border bg-card/60">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
          <h2 className="text-sm font-semibold">Machines</h2>
          <Pager total={report.machines_total} limit={report.limit} offset={report.offset} onChange={onPage} />
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[1040px] text-left text-xs">
            <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Machine</th>
                <th className="px-3 py-2 font-medium">Site</th>
                <th className="px-3 py-2 text-right font-medium">Availability</th>
                <th className="px-3 py-2 text-right font-medium">Utilisation</th>
                <th className="px-3 py-2 text-right font-medium">Downtime</th>
                <th className="px-3 py-2 text-right font-medium">Outside limits</th>
                <th className="px-3 py-2 text-right font-medium">Degradation</th>
                <th className="px-3 py-2 text-right font-medium">Failures</th>
                <th className="px-3 py-2 text-right font-medium">MTBF</th>
                <th className="px-3 py-2 text-right font-medium">MTTR</th>
                <th className="px-3 py-2 text-right font-medium">Open WOs</th>
                <th className="px-3 py-2 font-medium">Data</th>
              </tr>
            </thead>
            <tbody>
              {report.by_machine.map((m) => {
                const h = m.health;
                return (
                  <tr key={m.machine_id} className="border-t border-border hover:bg-secondary/30">
                    <td className="px-3 py-2">
                      <button type="button" className="font-medium hover:underline" onClick={() => onMachine(m.machine_id)}>
                        {m.tag}
                      </button>
                      <span className="ml-1.5 text-muted-foreground">{m.machine_type}</span>
                    </td>
                    <td className="px-3 py-2 text-muted-foreground">{m.site_code}</td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(m.figures.availability_pct, 1, "%")}</td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(m.figures.utilization_pct, 1, "%")}</td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(m.figures.downtime_hours, 1, " h")}</td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums">{fmtNum(m.figures.abnormal_hours, 1, " h")}</td>
                    <td
                      className="px-3 py-2 text-right font-mono tabular-nums"
                      title={
                        h.predictions
                          ? `${h.predictions} predictions; trend ${fmtNum(h.slope_per_day, 4)}/day (R² ${fmtNum(h.r2, 2)})`
                          : "No predictions in range"
                      }
                    >
                      {h.degradation_end === null
                        ? "—"
                        : `${fmtNum(h.degradation_end, 2)}${h.degradation_change !== null ? ` (${h.degradation_change >= 0 ? "+" : ""}${fmtNum(h.degradation_change, 2)})` : ""}`}
                    </td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums">{m.reliability.failures}</td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums" title={m.reliability.mtbf_note ?? undefined}>
                      {fmtNum(m.reliability.mtbf_hours, 1, " h")}
                    </td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums" title={m.reliability.mttr_note ?? undefined}>
                      {fmtNum(m.reliability.mttr_hours, 1, " h")}
                    </td>
                    <td className="px-3 py-2 text-right font-mono tabular-nums">{m.reliability.open_work_orders}</td>
                    <td className="px-3 py-2"><SourceChip source={m.figures.data_source} /></td>
                  </tr>
                );
              })}
              {report.by_machine.length === 0 && (
                <tr>
                  <td colSpan={12} className="px-3 py-6 text-center text-muted-foreground">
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
