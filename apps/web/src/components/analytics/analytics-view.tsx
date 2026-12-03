"use client";

import { ChevronRight, Printer, RefreshCw } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { EnergyTab } from "@/components/analytics/energy-tab";
import { InsightsTab } from "@/components/analytics/insights-tab";
import { OperationsTab } from "@/components/analytics/operations-tab";
import { OptimizationTab } from "@/components/analytics/optimization-tab";
import { CsvButton } from "@/components/analytics/shared";
import { AskCopilot } from "@/components/copilot/ask-copilot";
import { ErrorNote, Field, Input, Select } from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import {
  RANGE_PRESETS,
  analyticsApi,
  filterParams,
  presetWindow,
  type AnalyticsStatus,
  type EnergyReport,
  type Filters,
  type Granularity,
  type InsightsReport,
  type MachineRef,
  type OperationsReport,
  type RangePreset,
  type ScopeOut,
} from "@/lib/analytics";
import { MACHINE_TYPES } from "@/lib/api";
import { formatDate, toLocalInput } from "@/lib/operations";
import { cn } from "@/lib/utils";

const TABS = [
  { id: "energy", label: "Energy" },
  { id: "operations", label: "Operations" },
  { id: "insights", label: "Insights & recommendations" },
  { id: "optimization", label: "Optimisation" },
] as const;
type TabId = (typeof TABS)[number]["id"];
const OPS_PAGE = 50;

type Loaded =
  | { tab: "energy"; data: EnergyReport }
  | { tab: "operations"; data: OperationsReport }
  | { tab: "insights"; data: InsightsReport };

export function AnalyticsView() {
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const { me, siteId: headerSite } = useAuth();

  const tab = (TABS.find((t) => t.id === search.get("tab"))?.id ?? "energy") as TabId;
  const preset = (RANGE_PRESETS.find((r) => r.id === search.get("range"))?.id ?? "7d") as RangePreset;
  // "all" is an explicit choice of every site; without a choice the header's site applies.
  const rawSite = search.get("site");
  const site = rawSite === "all" ? "" : (rawSite ?? headerSite ?? "");
  const machineType = search.get("type") ?? "";
  const machine = search.get("machine") ?? "";
  const granularity = (search.get("granularity") ?? "") as Granularity | "";
  const customFrom = search.get("from") ?? "";
  const customTo = search.get("to") ?? "";

  const update = useCallback(
    (changes: Record<string, string | null>) => {
      const next = new URLSearchParams(search.toString());
      for (const [k, v] of Object.entries(changes)) {
        if (v === null || v === "") next.delete(k);
        else next.set(k, v);
      }
      router.replace(`${pathname}?${next.toString()}`, { scroll: false });
    },
    [router, pathname, search],
  );

  // "Refresh" moves the end of a rolling preset to now.
  const [now, setNow] = useState(() => new Date());
  const window_ = useMemo(
    () => presetWindow(preset, now, { start: customFrom, end: customTo }),
    [preset, now, customFrom, customTo],
  );
  const filters: Filters = useMemo(
    () => ({
      ...window_,
      site_id: site || undefined,
      machine_type: machineType || undefined,
      machine_id: machine || undefined,
      granularity: granularity || undefined,
    }),
    [window_, site, machineType, machine, granularity],
  );

  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  // The machine page resets whenever the filters change (keyed by them).
  const filterKey = JSON.stringify(filters);
  const [opsPage, setOpsPage] = useState({ key: filterKey, offset: 0 });
  const opsOffset = opsPage.key === filterKey ? opsPage.offset : 0;
  const setOpsOffset = (offset: number) => setOpsPage({ key: filterKey, offset });
  const [machines, setMachines] = useState<MachineRef[]>([]);
  const [status, setStatus] = useState<AnalyticsStatus | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    analyticsApi
      .machines({ ...filters, machine_id: undefined }, controller.signal)
      .then(setMachines, () => undefined);
    analyticsApi.status(controller.signal).then(setStatus, () => undefined);
    return () => controller.abort();
  }, [filters]);

  useEffect(() => {
    if (tab === "optimization") return;
    const controller = new AbortController();
    const t = setTimeout(() => {
      setLoading(true);
      const p: Promise<Loaded> =
        tab === "energy"
          ? analyticsApi.energy(filters, controller.signal).then((data) => ({ tab, data }))
          : tab === "operations"
            ? analyticsApi
                .operations(filters, { limit: OPS_PAGE, offset: opsOffset }, controller.signal)
                .then((data) => ({ tab, data }))
            : analyticsApi.insights(filters, controller.signal).then((data) => ({ tab, data }));
      p.then(
        (l) => {
          setLoaded(l);
          setError(null);
        },
        (e: unknown) => {
          if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Failed to load");
        },
      ).finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    }, 150);
    return () => {
      clearTimeout(t);
      controller.abort();
    };
  }, [tab, filters, opsOffset]);

  const busy = loading && tab !== "optimization";
  const sites = (me?.sites ?? []).filter((s) => !s.archived || s.id === site);
  const siteInfo = sites.find((s) => s.id === site);
  const machineInfo = machines.find((m) => m.machine_id === machine);
  const scope: ScopeOut | null = loaded && loaded.tab === tab ? loaded.data.scope : null;
  const params = filterParams(filters);
  const reportHref = `/analytics/report?${new URLSearchParams(
    Object.entries(params).filter((e): e is [string, string] => Boolean(e[1])),
  ).toString()}`;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end gap-3 rounded-lg border border-border bg-card/40 p-3">
        <Field label="Date range" className="w-40">
          <Select
            value={preset}
            onChange={(e) =>
              update(
                e.target.value === "custom"
                  ? {
                      range: "custom",
                      from: customFrom || toLocalInput(window_.start ?? null),
                      to: customTo || toLocalInput(window_.end ?? null),
                    }
                  : { range: e.target.value },
              )
            }
          >
            {RANGE_PRESETS.map((r) => (
              <option key={r.id} value={r.id}>
                {r.label}
              </option>
            ))}
          </Select>
        </Field>
        {preset === "custom" && (
          <>
            <Field label="From">
              <Input
                type="datetime-local"
                value={customFrom}
                onChange={(e) => update({ from: e.target.value })}
              />
            </Field>
            <Field label="To">
              <Input
                type="datetime-local"
                value={customTo}
                onChange={(e) => update({ to: e.target.value })}
              />
            </Field>
          </>
        )}
        <Field label="Site" className="w-48">
          <Select value={site} onChange={(e) => update({ site: e.target.value || "all", machine: null })}>
            <option value="all">All my sites</option>
            {sites.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} · {s.code}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Machine type" className="w-36">
          <Select value={machineType} onChange={(e) => update({ type: e.target.value, machine: null })}>
            <option value="">All types</option>
            {MACHINE_TYPES.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Machine" className="w-44">
          <Select value={machine} onChange={(e) => update({ machine: e.target.value })}>
            <option value="">All machines ({machines.length})</option>
            {machines.map((m) => (
              <option key={m.machine_id} value={m.machine_id}>
                {m.tag} · {m.site_code}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Periods" className="w-28">
          <Select value={granularity} onChange={(e) => update({ granularity: e.target.value })}>
            <option value="">Auto</option>
            <option value="hour">Hourly</option>
            <option value="day">Daily</option>
            <option value="week">Weekly</option>
            <option value="month">Monthly</option>
          </Select>
        </Field>
        <Button size="sm" variant="outline" onClick={() => setNow(new Date())} aria-label="Refresh">
          <RefreshCw aria-hidden className={busy ? "animate-spin" : undefined} />
          Refresh
        </Button>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <nav aria-label="Drill-down" className="flex items-center gap-1 text-sm">
          <button
            type="button"
            className={cn("hover:underline", !site && !machine ? "font-semibold" : "text-muted-foreground")}
            onClick={() => update({ site: "all", machine: null })}
          >
            {me?.organization.name ?? "Organization"}
          </button>
          {site && (
            <>
              <ChevronRight className="size-3.5 text-muted-foreground" aria-hidden />
              <button
                type="button"
                className={cn("hover:underline", !machine ? "font-semibold" : "text-muted-foreground")}
                onClick={() => update({ machine: null })}
              >
                {siteInfo ? `${siteInfo.name} · ${siteInfo.code}` : "Site"}
              </button>
            </>
          )}
          {machine && (
            <>
              <ChevronRight className="size-3.5 text-muted-foreground" aria-hidden />
              <span className="font-semibold">{machineInfo?.tag ?? "Machine"}</span>
              <Link href={`/machines/${machine}`} className="ml-2 text-[11px] text-muted-foreground hover:text-foreground hover:underline">
                Open machine
              </Link>
            </>
          )}
        </nav>
        <div className="flex flex-wrap items-center gap-2">
          <AskCopilot
            context={{
              page: "analytics",
              ...(site ? { site_id: site } : {}),
              ...(machine ? { machine_id: machine } : {}),
            }}
          />
          {tab === "energy" && <CsvButton kind="energy" params={params} label="Energy CSV" />}
          {tab === "operations" && <CsvButton kind="operations" params={params} label="Operations CSV" />}
          <CsvButton kind="report" params={params} label="Full report CSV" />
          <Button size="sm" variant="outline" asChild>
            <Link href={reportHref} target="_blank" rel="noopener">
              <Printer aria-hidden />
              Printable report
            </Link>
          </Button>
        </div>
      </div>

      <p className="text-[11px] text-muted-foreground">
        {scope ? (
          <>
            {formatDate(scope.start)} – {formatDate(scope.end)} · {scope.granularity} periods in {scope.timezone} ·{" "}
            {scope.machines} machine{scope.machines === 1 ? "" : "s"} ·{" "}
          </>
        ) : null}
        Data through {formatDate(status?.data_through ?? scope?.data_through ?? null)} (15-minute rollups, refreshed every
        minute)
        {scope?.notes.map((n) => (
          <span key={n} className="block text-warning">
            {n}
          </span>
        ))}
      </p>

      <div role="tablist" aria-label="Analytics" className="flex gap-1 overflow-x-auto border-b border-border">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            type="button"
            aria-selected={tab === t.id}
            className={cn(
              "-mb-px shrink-0 border-b-2 px-3 py-2 text-sm",
              tab === t.id
                ? "border-primary font-medium text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
            onClick={() => update({ tab: t.id === "energy" ? null : t.id })}
          >
            {t.label}
          </button>
        ))}
      </div>

      <ErrorNote error={error} />

      <div role="tabpanel" aria-busy={busy} className={cn(busy && loaded && "opacity-60 transition-opacity")}>
        {tab === "optimization" ? (
          <OptimizationTab
            siteId={site || undefined}
            machineIds={machine ? [machine] : machines.map((m) => m.machine_id)}
            machineCount={machine ? 1 : machines.length}
            start={window_.start}
            end={window_.end}
          />
        ) : loaded?.tab === "energy" && tab === "energy" ? (
          <EnergyTab
            report={loaded.data}
            onSite={(id) => update({ site: id, machine: null })}
            onMachine={(id) => update({ machine: id })}
          />
        ) : loaded?.tab === "operations" && tab === "operations" ? (
          <OperationsTab
            report={loaded.data}
            onMachine={(id) => update({ machine: id })}
            onPage={setOpsOffset}
          />
        ) : loaded?.tab === "insights" && tab === "insights" ? (
          <InsightsTab report={loaded.data} siteId={site || undefined} machineId={machine || undefined} />
        ) : (
          !error && <p className="py-10 text-center text-xs text-muted-foreground">Loading…</p>
        )}
      </div>
    </div>
  );
}
