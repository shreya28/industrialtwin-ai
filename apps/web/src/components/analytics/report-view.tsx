"use client";

import { Printer } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState, type ReactNode } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { CsvButton } from "@/components/analytics/shared";
import { Button } from "@/components/ui/button";
import {
  KIND_LABEL,
  SOURCE_LABEL,
  analyticsApi,
  filterParams,
  fmtNum,
  periodLabel,
  type AnalyticsReport,
  type Filters,
  type Granularity,
} from "@/lib/analytics";
import { formatDate } from "@/lib/operations";

function H2({ children }: { children: ReactNode }) {
  return <h2 className="mt-8 border-b border-zinc-300 pb-1 text-base font-semibold break-after-avoid">{children}</h2>;
}

function Table({ head, rows, right = [] }: { head: string[]; rows: ReactNode[][]; right?: number[] }) {
  return (
    <table className="mt-2 w-full border-collapse text-[11px]">
      <thead>
        <tr className="border-b border-zinc-400 text-left text-zinc-600">
          {head.map((h, i) => (
            <th key={h} className={`py-1 pr-3 font-medium ${right.includes(i) ? "text-right" : ""}`}>
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i} className="border-b border-zinc-200 break-inside-avoid">
            {r.map((c, j) => (
              <td key={j} className={`py-1 pr-3 align-top ${right.includes(j) ? "text-right tabular-nums" : ""}`}>
                {c}
              </td>
            ))}
          </tr>
        ))}
        {rows.length === 0 && (
          <tr>
            <td colSpan={head.length} className="py-2 text-zinc-500">
              None.
            </td>
          </tr>
        )}
      </tbody>
    </table>
  );
}

export function ReportView() {
  const search = useSearchParams();
  const { me } = useAuth();
  const filters: Filters = useMemo(
    () => ({
      start: search.get("start") ?? undefined,
      end: search.get("end") ?? undefined,
      site_id: search.get("site_id") ?? undefined,
      machine_type: search.get("machine_type") ?? undefined,
      machine_id: search.get("machine_id") ?? undefined,
      granularity: (search.get("granularity") as Granularity | null) ?? undefined,
    }),
    [search],
  );
  const [rep, setRep] = useState<AnalyticsReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    analyticsApi.report(filters, controller.signal).then(setRep, (e: unknown) => {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Failed to load");
    });
    return () => controller.abort();
  }, [filters]);

  if (error) return <p className="p-8 text-sm text-red-700">{error}</p>;
  if (!rep) return <p className="p-8 text-sm text-zinc-500">Preparing report…</p>;

  const { scope, energy: e, operations: o, insights } = rep;
  const label = (iso: string) => periodLabel(iso, scope.granularity, scope.timezone);
  const opsById = new Map(o.by_machine.map((m) => [m.machine_id, m]));
  const simulated = e.totals.data_source === "simulated" || e.totals.data_source === "mixed";

  return (
    <article className="mx-auto max-w-[1000px] px-8 py-8 print:max-w-none print:px-0 print:py-0">
      <div className="flex items-start justify-between gap-4">
        <div>
          <p className="text-[11px] uppercase tracking-wider text-zinc-500">{me?.organization.name}</p>
          <h1 className="text-xl font-semibold">Energy and operations report</h1>
          <p className="mt-1 text-xs text-zinc-600">
            {formatDate(scope.start)} – {formatDate(scope.end)} · {scope.granularity} periods in {scope.timezone}
          </p>
          <p className="text-xs text-zinc-600">
            Sites: {scope.sites.map((s) => `${s.name} (${s.code})`).join(", ") || "none"} · {scope.machines} machine
            {scope.machines === 1 ? "" : "s"}
          </p>
          <p className="text-[11px] text-zinc-500">
            Generated {formatDate(rep.generated_at)} · data through {formatDate(scope.data_through)}
          </p>
        </div>
        <div className="flex gap-2 print:hidden">
          <CsvButton kind="report" params={filterParams(filters)} label="CSV" />
          <Button size="sm" onClick={() => window.print()}>
            <Printer aria-hidden />
            Print / PDF
          </Button>
        </div>
      </div>
      {simulated && (
        <p className="mt-3 rounded border border-amber-400 bg-amber-50 px-3 py-2 text-[11px] text-amber-900">
          {SOURCE_LABEL[e.totals.data_source]} data: some or all readings in this report come from the built-in simulator,
          not from connected equipment.
        </p>
      )}
      {scope.notes.map((n) => (
        <p key={n} className="mt-2 text-[11px] text-amber-800">
          {n}
        </p>
      ))}

      <H2>Key figures</H2>
      <Table
        head={["Metric", "Value", "Metric", "Value"]}
        right={[1, 3]}
        rows={[
          ["Energy", fmtNum(e.totals.energy_kwh, 1, " kWh"), "Availability", fmtNum(o.totals.availability_pct, 1, "%")],
          ["Average power", fmtNum(e.totals.avg_power_kw, 1, " kW"), "Utilisation", fmtNum(o.totals.utilization_pct, 1, "%")],
          ["Peak (1-min average)", fmtNum(e.totals.peak_power_kw, 1, " kW"), "Downtime", fmtNum(o.totals.downtime_hours, 1, " h")],
          ["Power data coverage", fmtNum(e.totals.coverage_pct, 0, "%"), "Time outside limits", fmtNum(o.totals.abnormal_hours, 1, " h")],
          ["Failures (high/critical incidents)", String(o.reliability.failures), "MTBF", o.reliability.mtbf_hours === null ? (o.reliability.mtbf_note ?? "—") : fmtNum(o.reliability.mtbf_hours, 1, " h")],
          ["Work orders completed", String(o.reliability.work_orders_completed), "MTTR", o.reliability.mttr_hours === null ? (o.reliability.mttr_note ?? "—") : fmtNum(o.reliability.mttr_hours, 1, " h")],
        ]}
      />

      <H2>Trend by period</H2>
      <Table
        head={["Period", "Energy (kWh)", "Avg power (kW)", "Availability", "Utilisation", "Downtime (h)", "Mean degradation", "Failures"]}
        right={[1, 2, 3, 4, 5, 6, 7]}
        rows={e.series.map((p, i) => {
          const op = o.series[i];
          return [
            label(p.start),
            fmtNum(p.energy_kwh, 2),
            fmtNum(p.avg_power_kw, 2),
            fmtNum(op?.availability_pct ?? null, 1, "%"),
            fmtNum(op?.utilization_pct ?? null, 1, "%"),
            fmtNum(op?.downtime_hours ?? null, 2),
            fmtNum(op?.avg_degradation ?? null, 3),
            String(op?.failures ?? 0),
          ];
        })}
      />

      {e.by_site.length > 1 && (
        <>
          <H2>Sites</H2>
          <Table
            head={["Site", "Machines", "Energy (kWh)", "Share", "Availability", "Downtime (h)", "Failures"]}
            right={[1, 2, 3, 4, 5, 6]}
            rows={e.by_site.map((s) => {
              const os = o.by_site.find((x) => x.id === s.id);
              return [
                `${s.name} (${s.code})`,
                String(s.machines),
                fmtNum(s.energy_kwh, 1),
                fmtNum(s.share_pct, 1, "%"),
                fmtNum(os?.figures.availability_pct ?? null, 1, "%"),
                fmtNum(os?.figures.downtime_hours ?? null, 1),
                String(os?.reliability.failures ?? 0),
              ];
            })}
          />
        </>
      )}

      <H2>Machines</H2>
      <Table
        head={["Machine", "Site", "Energy (kWh)", "Avg kW", "kWh/run-h", "Availability", "Utilisation", "Downtime (h)", "Degradation", "Failures", "Data"]}
        right={[2, 3, 4, 5, 6, 7, 8, 9]}
        rows={e.by_machine.map((m) => {
          const om = opsById.get(m.machine_id);
          return [
            `${m.tag} (${m.machine_type})`,
            m.site_code,
            fmtNum(m.energy_kwh, 1),
            fmtNum(m.avg_power_kw, 1),
            fmtNum(m.kwh_per_running_hour, 2),
            fmtNum(om?.figures.availability_pct ?? null, 1, "%"),
            fmtNum(om?.figures.utilization_pct ?? null, 1, "%"),
            fmtNum(om?.figures.downtime_hours ?? null, 1),
            fmtNum(om?.health.degradation_end ?? null, 2),
            String(om?.reliability.failures ?? 0),
            SOURCE_LABEL[m.data_source],
          ];
        })}
      />

      <H2>Insights (against the previous {insights.baseline_days} days)</H2>
      {insights.insights.length === 0 ? (
        <p className="mt-2 text-[11px] text-zinc-600">Nothing unusual against the baseline for machines with enough data.</p>
      ) : (
        <ol className="mt-2 space-y-2 text-[11px]">
          {insights.insights.map((i) => (
            <li key={i.key} className="break-inside-avoid">
              <p className="font-medium">
                [{i.severity}] {i.title} <span className="font-normal text-zinc-500">— {KIND_LABEL[i.kind] ?? i.kind}, confidence {i.confidence}{i.simulated ? ", simulated data" : ""}{i.already_alerted ? ", already alerted" : ""}</span>
              </p>
              <p className="text-zinc-700">{i.explanation}</p>
            </li>
          ))}
        </ol>
      )}

      <H2>Open recommendations ({rep.recommendations_total})</H2>
      {rep.recommendations.length === 0 ? (
        <p className="mt-2 text-[11px] text-zinc-600">No open recommendations for these machines.</p>
      ) : (
        <ol className="mt-2 space-y-2 text-[11px]">
          {rep.recommendations.map((r) => (
            <li key={r.id} className="break-inside-avoid">
              <p className="font-medium">
                AR-{r.number} · {r.tag} · [{r.severity}] {r.title}{" "}
                <span className="font-normal text-zinc-500">
                  ({r.status}; impact {r.impact}, confidence {r.confidence}, priority {fmtNum(r.priority, 2)})
                </span>
              </p>
              <p>{r.action}</p>
              <p className="text-zinc-600">Evidence: {r.impact_detail}</p>
              {r.work_order && <p className="text-zinc-600">Work order WO-{r.work_order.number} ({r.work_order.status})</p>}
            </li>
          ))}
        </ol>
      )}

      <H2>Definitions and limitations</H2>
      <ul className="mt-2 list-disc space-y-1 pl-5 text-[11px] text-zinc-700">
        {[...e.assumptions, ...o.assumptions].map((a) => (
          <li key={a}>{a}</li>
        ))}
      </ul>
    </article>
  );
}
