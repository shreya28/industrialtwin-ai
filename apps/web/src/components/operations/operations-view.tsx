"use client";

import { ArrowDownUp, Search } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { AlertsPanel, useDebounced } from "@/components/operations/alerts-panel";
import { IncidentsPanel } from "@/components/operations/incidents-panel";
import {
  ErrorNote,
  Field,
  Input,
  Pager,
  Select,
  SeverityBadge,
} from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { useLiveStream, type LiveEvent } from "@/lib/live";
import {
  formatDate,
  ops,
  SEVERITIES,
  SEVERITY_META,
  type MachineOperations,
  type OperationsSummary,
} from "@/lib/operations";
import { cn } from "@/lib/utils";

const TABS = [
  { id: "alerts", label: "Alerts" },
  { id: "incidents", label: "Incidents" },
  { id: "machines", label: "Machines" },
] as const;
/** Milestone 8 moved these to Settings; old links still land in the right place. */
const MOVED: Record<string, string> = { team: "/settings?tab=team", audit: "/settings?tab=audit" };
type Tab = (typeof TABS)[number]["id"];
const REFRESH_MS = 15_000;

function Kpi({
  label,
  value,
  hint,
  tone,
  href,
}: {
  label: string;
  value: number | string;
  hint?: React.ReactNode;
  tone?: "critical" | "warning";
  href?: string;
}) {
  const inner = (
    <>
      <p className="text-[11px] text-muted-foreground">{label}</p>
      <p
        className={cn(
          "font-mono text-2xl font-semibold tabular-nums",
          tone === "critical" && Number(value) > 0 && "text-destructive",
          tone === "warning" && Number(value) > 0 && "text-warning",
        )}
      >
        {value}
      </p>
      {hint && <div className="mt-0.5 text-[10px] text-muted-foreground">{hint}</div>}
    </>
  );
  const cls = "rounded-lg border border-border bg-card/70 px-3 py-2";
  return href ? (
    <Link href={href} className={cn(cls, "transition-colors hover:border-primary/60")}>
      {inner}
    </Link>
  ) : (
    <div className={cls}>{inner}</div>
  );
}

function SummaryTiles({ summary }: { summary: OperationsSummary | null }) {
  if (!summary) {
    return <div className="h-[88px] animate-pulse rounded-lg border border-border bg-card/40" />;
  }
  return (
    <section aria-label="Operations summary" className="space-y-2">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Kpi
          label="Unresolved critical"
          value={summary.unresolved_critical}
          tone="critical"
          hint="critical alerts + open critical incidents"
          href="/operations?tab=alerts"
        />
        <Kpi
          label="Active alerts"
          value={summary.active_alerts_total}
          hint={`${summary.unacknowledged_alerts} not acknowledged`}
          href="/operations?tab=alerts"
        />
        <Kpi
          label="Open incidents"
          value={summary.open_incidents_total}
          hint={`${summary.open_incidents.investigating ?? 0} investigating`}
          href="/operations?tab=incidents"
        />
        <Kpi
          label="Pending work orders"
          value={(summary.work_orders.pending ?? 0) + (summary.work_orders.scheduled ?? 0)}
          hint={`${summary.work_orders.in_progress ?? 0} in progress`}
          href="/maintenance"
        />
        <Kpi
          label="Overdue maintenance"
          value={summary.overdue_work_orders}
          tone="warning"
          href="/maintenance"
        />
        <div className="rounded-lg border border-border bg-card/70 px-3 py-2">
          <p className="text-[11px] text-muted-foreground">Active alerts by severity</p>
          <ul className="mt-1 space-y-0.5">
            {[...SEVERITIES].reverse().map((s) => (
              <li key={s} className="flex items-center justify-between text-[11px]">
                <span className="inline-flex items-center gap-1.5">
                  <span className="size-2 rounded-sm" style={{ background: SEVERITY_META[s].color }} aria-hidden />
                  {SEVERITY_META[s].label}
                </span>
                <span className="font-mono tabular-nums">{summary.active_alerts[s]}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
      <p className="text-[11px] text-muted-foreground">
        Alert engine last ran {summary.engine_last_run_at ? formatDate(summary.engine_last_run_at) : "— not yet"}
        {summary.simulated && " · every monitored machine is currently fed by the simulator, so alerts reflect simulated data"}
      </p>
    </section>
  );
}

function MachinesPanel({ refreshKey }: { refreshKey: number }) {
  const [search, setSearch] = useState("");
  const q = useDebounced(search);
  const [activity, setActivity] = useState(false);
  const [sort, setSort] = useState("severity");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ items: MachineOperations[]; total: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const LIMIT = 25;

  useEffect(() => {
    const controller = new AbortController();
    ops
      .machines({ q, with_activity: activity || undefined, sort, order, limit: LIMIT, offset }, controller.signal)
      .then(
        (p) => {
          setData(p);
          setError(null);
        },
        (e: unknown) => {
          if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Failed to load");
        },
      );
    return () => controller.abort();
  }, [q, activity, sort, order, offset, refreshKey]);

  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setOffset(0);
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Search" className="min-w-40 flex-1">
          <span className="relative">
            <Search className="pointer-events-none absolute left-2 top-2 size-4 text-muted-foreground" aria-hidden />
            <Input
              className="w-full pl-7"
              placeholder="Machine tag or name"
              value={search}
              onChange={(e) => reset(setSearch)(e.target.value)}
            />
          </span>
        </Field>
        <Field label="Sort">
          <span className="flex gap-1">
            <Select value={sort} onChange={(e) => reset(setSort)(e.target.value)}>
              <option value="severity">Worst active alert</option>
              <option value="active_alerts">Active alerts</option>
              <option value="incidents_total">Incidents</option>
              <option value="work_orders_open">Open work orders</option>
              <option value="tag">Tag</option>
            </Select>
            <Button
              size="icon"
              variant="outline"
              aria-label={`Order: ${order === "desc" ? "descending" : "ascending"}`}
              onClick={() => reset(setOrder)(order === "desc" ? "asc" : "desc")}
            >
              <ArrowDownUp />
            </Button>
          </span>
        </Field>
        <label className="flex h-8 items-center gap-2 text-xs">
          <input type="checkbox" checked={activity} onChange={(e) => reset(setActivity)(e.target.checked)} />
          Only machines with history
        </label>
      </div>
      <ErrorNote error={error} />
      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full min-w-[760px] text-left text-xs">
          <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">Machine</th>
              <th className="px-3 py-2 font-medium">Active alerts</th>
              <th className="px-3 py-2 font-medium">Incidents (open / total)</th>
              <th className="px-3 py-2 font-medium">Last incident</th>
              <th className="px-3 py-2 font-medium">Open work orders</th>
              <th className="px-3 py-2 font-medium">Maintenance done</th>
              <th className="px-3 py-2 font-medium">Last maintenance</th>
            </tr>
          </thead>
          <tbody>
            {data?.items.map((m) => (
              <tr key={m.asset_id} className="border-t border-border hover:bg-secondary/30">
                <td className="px-3 py-2">
                  <Link href={`/machines/${m.asset_id}#operations`} className="hover:underline">
                    <span className="font-mono font-medium">{m.machine_tag}</span>{" "}
                    <span className="text-muted-foreground">{m.machine_name}</span>
                  </Link>
                </td>
                <td className="px-3 py-2">
                  <span className="inline-flex items-center gap-2">
                    <span className="font-mono tabular-nums">{m.active_alerts}</span>
                    {m.worst_active_severity && <SeverityBadge severity={m.worst_active_severity} />}
                  </span>
                </td>
                <td className="px-3 py-2 font-mono tabular-nums">
                  {m.incidents_open} / {m.incidents_total}
                </td>
                <td className="px-3 py-2 text-muted-foreground">{formatDate(m.last_incident_at)}</td>
                <td className="px-3 py-2 font-mono tabular-nums">{m.work_orders_open}</td>
                <td className="px-3 py-2 font-mono tabular-nums">{m.maintenance_completed}</td>
                <td className="px-3 py-2 text-muted-foreground">{formatDate(m.last_maintenance_at)}</td>
              </tr>
            ))}
            {data?.items.length === 0 && (
              <tr>
                <td colSpan={7} className="px-3 py-6 text-center text-muted-foreground">
                  No machines match.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {data && <Pager total={data.total} limit={LIMIT} offset={offset} onChange={setOffset} />}
    </div>
  );
}

export function OperationsView() {
  const router = useRouter();
  const params = useSearchParams();
  const requested = params.get("tab");
  const tab: Tab = TABS.some((t) => t.id === requested) ? (requested as Tab) : "alerts";
  const focusAlert = params.get("alert");
  const [summary, setSummary] = useState<OperationsSummary | null>(null);
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const refresh = useCallback(() => setRefreshKey((k) => k + 1), []);

  useEffect(() => {
    if (requested && MOVED[requested]) router.replace(MOVED[requested]);
  }, [requested, router]);

  useEffect(() => {
    const controller = new AbortController();
    ops.summary(controller.signal).then(
      (s) => {
        setSummary(s);
        setSummaryError(null);
      },
      (e: unknown) => {
        if (!controller.signal.aborted) setSummaryError(e instanceof Error ? e.message : "API unreachable");
      },
    );
    return () => controller.abort();
  }, [refreshKey]);

  useEffect(() => {
    const timer = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(timer);
  }, [refresh]);

  useLiveStream(
    useCallback(
      (event: LiveEvent) => {
        if (event.type === "alerts") refresh();
      },
      [refresh],
    ),
  );

  return (
    <div className="space-y-5">
      <ErrorNote error={summaryError} />
      <SummaryTiles summary={summary} />
      <div role="tablist" aria-label="Operations" className="flex gap-1 overflow-x-auto border-b border-border">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={tab === t.id}
            className={cn(
              "-mb-px shrink-0 border-b-2 px-3 py-2 text-sm",
              tab === t.id
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
            onClick={() => router.replace(`/operations?tab=${t.id}`, { scroll: false })}
          >
            {t.label}
          </button>
        ))}
        <Link
          href="/settings?tab=team"
          className="ml-auto shrink-0 self-center px-2 text-[11px] text-muted-foreground hover:text-foreground"
        >
          Team and audit log are in Settings →
        </Link>
      </div>
      <div role="tabpanel">
        {tab === "alerts" && <AlertsPanel
            key={focusAlert ?? "list"}
            refreshKey={refreshKey}
            focusId={focusAlert}
            onChanged={refresh}
          />}
        {tab === "incidents" && <IncidentsPanel refreshKey={refreshKey} onChanged={refresh} />}
        {tab === "machines" && <MachinesPanel refreshKey={refreshKey} />}
      </div>
    </div>
  );
}
