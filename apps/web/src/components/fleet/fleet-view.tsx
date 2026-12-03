"use client";

import {
  AlertOctagon,
  Building2,
  CircleSlash,
  Cpu,
  FlaskConical,
  Gauge,
  Siren,
  Wrench,
  Zap,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState, type ReactNode } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { AskCopilot } from "@/components/copilot/ask-copilot";
import {
  ErrorNote,
  Field,
  Input,
  Select,
} from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { MACHINE_STATES, MACHINE_TYPES } from "@/lib/api";
import { orgApi, type FleetOverview, type FleetSite } from "@/lib/auth";
import { formatDate, toLocalInput } from "@/lib/operations";
import { cn } from "@/lib/utils";

const RANGES = [
  { id: "24h", label: "24 hours", hours: 24 },
  { id: "7d", label: "7 days", hours: 24 * 7 },
  { id: "30d", label: "30 days", hours: 24 * 30 },
  { id: "custom", label: "Custom", hours: 0 },
] as const;
type RangeId = (typeof RANGES)[number]["id"];

const fmt = (v: number | null | undefined, digits = 1, unit = "") =>
  v === null || v === undefined ? "—" : `${v.toFixed(digits)}${unit}`;

/** Ranks sites by highest failure risk, then high-risk machine count (as the API does). */
export function rankByRisk(sites: FleetSite[], ranking: string[]): FleetSite[] {
  const byId = new Map(sites.map((s) => [s.site_id, s]));
  return ranking
    .map((id) => byId.get(id))
    .filter((s): s is FleetSite => s !== undefined);
}

function Tile({
  icon,
  label,
  value,
  detail,
  tone,
}: {
  icon: ReactNode;
  label: string;
  value: ReactNode;
  detail?: ReactNode;
  tone?: "critical" | "warning";
}) {
  return (
    <div className="rounded-lg border border-border bg-card/60 p-3">
      <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
        {icon}
        {label}
      </div>
      <p
        className={cn(
          "mt-1 font-mono text-2xl font-semibold tabular-nums",
          tone === "critical" && "text-destructive",
          tone === "warning" && "text-warning",
        )}
      >
        {value}
      </p>
      {detail && (
        <p className="mt-0.5 text-[11px] text-muted-foreground">{detail}</p>
      )}
    </div>
  );
}

/** One horizontal bar per site; values are labelled, the bar is a single hue. */
function BarList({
  rows,
  max,
  format,
  empty,
  label,
}: {
  rows: { id: string; name: string; value: number | null; note?: string }[];
  max: number;
  format: (v: number) => string;
  empty: string;
  label: string;
}) {
  if (rows.every((r) => r.value === null)) {
    return <p className="py-4 text-xs text-muted-foreground">{empty}</p>;
  }
  return (
    <ul className="space-y-2" aria-label={label}>
      {rows.map((r) => (
        <li
          key={r.id}
          className="grid grid-cols-[minmax(0,8rem)_1fr_auto] items-center gap-2 text-xs"
        >
          <span className="truncate" title={r.name}>
            {r.name}
          </span>
          <span className="h-2 overflow-hidden rounded-full bg-secondary/60">
            {r.value !== null && (
              <span
                className="block h-full rounded-full bg-primary"
                style={{
                  width: `${Math.max(2, Math.min(100, (r.value / max) * 100))}%`,
                }}
                title={`${r.name}: ${format(r.value)}${r.note ? ` · ${r.note}` : ""}`}
              />
            )}
          </span>
          <span className="w-24 text-right font-mono tabular-nums text-muted-foreground">
            {r.value === null ? "no data" : format(r.value)}
          </span>
        </li>
      ))}
    </ul>
  );
}

function SourceChip({ source }: { source: FleetSite["data_source"] }) {
  if (source === "none")
    return (
      <span className="text-[11px] text-muted-foreground">no telemetry</span>
    );
  return (
    <span
      className="inline-flex items-center gap-1 rounded-md border border-border px-1.5 py-0.5 text-[11px] text-muted-foreground"
      title={
        source === "real"
          ? "Readings from connected equipment"
          : "Readings from the built-in simulator"
      }
    >
      {source !== "real" && <FlaskConical className="size-3" aria-hidden />}
      {source === "simulated"
        ? "Simulated"
        : source === "mixed"
          ? "Partly simulated"
          : "Live"}
    </span>
  );
}

export function FleetView() {
  const router = useRouter();
  const { me, siteId, setSiteId } = useAuth();
  const [site, setSite] = useState<string>(siteId ?? "");
  const [machineType, setMachineType] = useState("");
  const [state, setState] = useState("");
  const [range, setRange] = useState<RangeId>("24h");
  const [customStart, setCustomStart] = useState(() =>
    toLocalInput(new Date(Date.now() - 86_400_000).toISOString()),
  );
  const [customEnd, setCustomEnd] = useState(() =>
    toLocalInput(new Date().toISOString()),
  );
  const [includeArchived, setIncludeArchived] = useState(false);
  const [data, setData] = useState<FleetOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const window_ = useMemo(() => {
    if (range === "custom") {
      return {
        start: customStart ? new Date(customStart).toISOString() : undefined,
        end: customEnd ? new Date(customEnd).toISOString() : undefined,
      };
    }
    const hours = RANGES.find((r) => r.id === range)?.hours ?? 24;
    const end = new Date();
    return {
      start: new Date(end.getTime() - hours * 3_600_000).toISOString(),
      end: end.toISOString(),
    };
  }, [range, customStart, customEnd]);

  useEffect(() => {
    const controller = new AbortController();
    const t = setTimeout(() => {
      setLoading(true);
      orgApi
        .fleet(
          {
            site_id: site || undefined,
            machine_type: machineType || undefined,
            state: state || undefined,
            include_archived: includeArchived || undefined,
            ...window_,
          },
          controller.signal,
        )
        .then(
          (d) => {
            setData(d);
            setError(null);
          },
          (e: unknown) => {
            if (!controller.signal.aborted)
              setError(e instanceof Error ? e.message : "Failed to load");
          },
        )
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, 150);
    return () => {
      clearTimeout(t);
      controller.abort();
    };
  }, [site, machineType, state, includeArchived, window_]);

  const ranked = useMemo(
    () => (data ? rankByRisk(data.sites, data.risk_ranking) : []),
    [data],
  );
  const sites = me?.sites ?? [];
  const totals = data?.totals;

  const openSite = (id: string) => {
    setSiteId(id);
    router.push("/");
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-end gap-2">
        <AskCopilot
          context={{ page: "fleet", ...(site ? { site_id: site } : {}) }}
          question="Compare energy consumption across sites for the last 7 days"
          label="Compare sites with Copilot"
        />
        <AskCopilot
          context={{ page: "fleet", ...(site ? { site_id: site } : {}) }}
          question="Which machine has the highest failure risk?"
          label="Highest risk"
        />
      </div>
      <div className="flex flex-wrap items-end gap-3 rounded-lg border border-border bg-card/40 p-3">
        <Field label="Site" className="w-48">
          <Select value={site} onChange={(e) => setSite(e.target.value)}>
            <option value="">All my sites</option>
            {sites
              .filter((s) => includeArchived || !s.archived)
              .map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} · {s.code}
                </option>
              ))}
          </Select>
        </Field>
        <Field label="Machine type" className="w-36">
          <Select
            value={machineType}
            onChange={(e) => setMachineType(e.target.value)}
          >
            <option value="">All types</option>
            {MACHINE_TYPES.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Health status" className="w-36">
          <Select value={state} onChange={(e) => setState(e.target.value)}>
            <option value="">Any state</option>
            {MACHINE_STATES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Date range" className="w-32">
          <Select
            value={range}
            onChange={(e) => setRange(e.target.value as RangeId)}
          >
            {RANGES.map((r) => (
              <option key={r.id} value={r.id}>
                {r.label}
              </option>
            ))}
          </Select>
        </Field>
        {range === "custom" && (
          <>
            <Field label="From">
              <Input
                type="datetime-local"
                value={customStart}
                onChange={(e) => setCustomStart(e.target.value)}
              />
            </Field>
            <Field label="To">
              <Input
                type="datetime-local"
                value={customEnd}
                onChange={(e) => setCustomEnd(e.target.value)}
              />
            </Field>
          </>
        )}
        <label className="flex h-8 items-center gap-1.5 text-xs text-muted-foreground">
          <input
            type="checkbox"
            checked={includeArchived}
            onChange={(e) => setIncludeArchived(e.target.checked)}
          />
          Include archived
        </label>
        {loading && (
          <span className="h-8 self-end text-[11px] leading-8 text-muted-foreground">
            Updating…
          </span>
        )}
      </div>

      <ErrorNote error={error} />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Tile
          icon={<Building2 className="size-3.5" />}
          label="Sites"
          value={totals?.sites ?? "—"}
        />
        <Tile
          icon={<Cpu className="size-3.5" />}
          label="Machines"
          value={totals?.machines ?? "—"}
          detail={
            totals
              ? `${totals.machines_by_state.critical ?? 0} critical · ${totals.machines_by_state.offline ?? 0} offline`
              : undefined
          }
        />
        <Tile
          icon={<Siren className="size-3.5" />}
          label="Active alerts"
          value={totals?.active_alerts ?? "—"}
          detail={totals ? `${totals.critical_alerts} critical` : undefined}
          tone={totals && totals.critical_alerts > 0 ? "critical" : undefined}
        />
        <Tile
          icon={<AlertOctagon className="size-3.5" />}
          label="Open incidents"
          value={totals?.open_incidents ?? "—"}
        />
        <Tile
          icon={<Wrench className="size-3.5" />}
          label="Pending maintenance"
          value={totals?.pending_work_orders ?? "—"}
          detail={totals ? `${totals.overdue_work_orders} overdue` : undefined}
          tone={
            totals && totals.overdue_work_orders > 0 ? "warning" : undefined
          }
        />
        <Tile
          icon={<Zap className="size-3.5" />}
          label="Energy (estimated)"
          value={totals ? fmt(totals.energy_kwh, 1, " kWh") : "—"}
          detail="From reported power"
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="rounded-lg border border-border bg-card/60 p-4">
          <h2 className="text-sm font-semibold">Highest failure risk</h2>
          <p className="mb-3 text-[11px] text-muted-foreground">
            Highest latest risk score per site (0–1, a ranking, not a
            probability).
          </p>
          <BarList
            label="Failure risk by site"
            rows={ranked.map((s) => ({
              id: s.site_id,
              name: s.name,
              value: s.risk.max_failure_risk,
              note: s.risk.riskiest_machine
                ? `riskiest: ${s.risk.riskiest_machine}`
                : undefined,
            }))}
            max={1}
            format={(v) => v.toFixed(2)}
            empty="No predictions yet for these machines."
          />
        </section>
        <section className="rounded-lg border border-border bg-card/60 p-4">
          <h2 className="text-sm font-semibold">Machine health</h2>
          <p className="mb-3 text-[11px] text-muted-foreground">
            Mean of 100 × (1 − degradation) over machines with a prediction.
          </p>
          <BarList
            label="Mean machine health by site"
            rows={(data?.sites ?? []).map((s) => ({
              id: s.site_id,
              name: s.name,
              value: s.health.mean_health_pct,
              note: `lowest ${fmt(s.health.min_health_pct, 0, "%")}`,
            }))}
            max={100}
            format={(v) => `${v.toFixed(0)}%`}
            empty="No predictions yet for these machines."
          />
        </section>
      </div>

      <section className="rounded-lg border border-border bg-card/60">
        <div className="flex items-center justify-between border-b border-border px-4 py-3">
          <h2 className="text-sm font-semibold">Compare sites</h2>
          {data && (
            <p className="text-[11px] text-muted-foreground">
              {formatDate(data.start)} – {formatDate(data.end)}
            </p>
          )}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[960px] text-left text-xs">
            <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Site</th>
                <th className="px-3 py-2 text-right font-medium">Machines</th>
                <th className="px-3 py-2 text-right font-medium">Health</th>
                <th className="px-3 py-2 text-right font-medium">Max risk</th>
                <th className="px-3 py-2 text-right font-medium">High risk</th>
                <th className="px-3 py-2 text-right font-medium">Alerts</th>
                <th className="px-3 py-2 text-right font-medium">Incidents</th>
                <th className="px-3 py-2 text-right font-medium">
                  Maintenance
                </th>
                <th className="px-3 py-2 text-right font-medium">Energy</th>
                <th className="px-3 py-2 text-right font-medium">
                  Utilization
                </th>
                <th
                  className="px-3 py-2 text-right font-medium"
                  title="Machine-minutes in the range with telemetry"
                >
                  Coverage
                </th>
                <th className="px-3 py-2 font-medium">Data</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {data?.sites.map((s) => (
                <tr key={s.site_id} className="border-t border-border">
                  <td className="px-3 py-2">
                    <p className="font-medium">{s.name}</p>
                    <p className="font-mono text-[10px] text-muted-foreground">
                      {s.code}
                      {s.archived && " · archived"}
                    </p>
                  </td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">
                    {s.machines}
                    {(s.machines_by_state.critical ?? 0) > 0 && (
                      <span className="ml-1 text-destructive">
                        ({s.machines_by_state.critical} crit)
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">
                    {fmt(s.health.mean_health_pct, 0, "%")}
                  </td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">
                    {fmt(s.risk.max_failure_risk, 2)}
                    {s.risk.riskiest_machine && (
                      <span className="block text-[10px] text-muted-foreground">
                        {s.risk.riskiest_machine}
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">
                    {s.risk.machines_high_risk}
                  </td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">
                    {s.active_alerts_total}
                    {s.active_alerts.critical > 0 && (
                      <span className="ml-1 text-destructive">
                        ({s.active_alerts.critical} crit)
                      </span>
                    )}
                    <span className="block text-[10px] text-muted-foreground">
                      {s.alerts_raised} raised in range
                    </span>
                  </td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">
                    {s.open_incidents}
                    <span className="block text-[10px] text-muted-foreground">
                      {s.incidents_opened} opened
                    </span>
                  </td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">
                    {s.pending_work_orders}
                    {s.overdue_work_orders > 0 && (
                      <span className="ml-1 text-warning">
                        ({s.overdue_work_orders} overdue)
                      </span>
                    )}
                    <span className="block text-[10px] text-muted-foreground">
                      {s.work_orders_completed} completed
                    </span>
                  </td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">
                    {fmt(s.energy.energy_kwh, 1, " kWh")}
                  </td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">
                    {fmt(s.energy.utilization_pct, 0, "%")}
                  </td>
                  <td className="px-3 py-2 text-right font-mono tabular-nums">
                    {fmt(s.energy.coverage_pct, 0, "%")}
                  </td>
                  <td className="px-3 py-2">
                    <SourceChip source={s.data_source} />
                  </td>
                  <td className="px-3 py-2 text-right">
                    <Button
                      size="xs"
                      variant="outline"
                      onClick={() => openSite(s.site_id)}
                    >
                      <Gauge /> Dashboard
                    </Button>
                  </td>
                </tr>
              ))}
              {data?.sites.length === 0 && (
                <tr>
                  <td
                    colSpan={13}
                    className="px-3 py-8 text-center text-muted-foreground"
                  >
                    No sites match.{" "}
                    {sites.length === 0 &&
                      "You have not been given access to any site yet."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      {data && (
        <section className="grid gap-3 md:grid-cols-2">
          <div className="rounded-lg border border-border bg-card/40 p-4">
            <h2 className="flex items-center gap-1.5 text-sm font-semibold">
              <CircleSlash
                className="size-4 text-muted-foreground"
                aria-hidden
              />{" "}
              Not available
            </h2>
            <ul className="mt-2 space-y-2 text-xs">
              {data.unavailable.map((u) => (
                <li key={u.metric}>
                  <span className="font-medium">
                    {u.metric.replace(/_/g, " ")}
                  </span>
                  <span className="text-muted-foreground"> — {u.reason}</span>
                </li>
              ))}
            </ul>
          </div>
          <div className="rounded-lg border border-border bg-card/40 p-4">
            <h2 className="text-sm font-semibold">
              How these numbers are made
            </h2>
            <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-muted-foreground">
              {data.notes.map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
          </div>
        </section>
      )}
    </div>
  );
}
