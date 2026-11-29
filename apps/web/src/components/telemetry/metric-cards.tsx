import { Activity, AlertOctagon, AlertTriangle, Boxes, Thermometer, Zap } from "lucide-react";
import type { ReactNode } from "react";

import type { DashboardOverview } from "@/lib/api";

function Tile({
  label,
  value,
  sub,
  icon,
}: {
  label: string;
  value: string;
  sub: string;
  icon: ReactNode;
}) {
  return (
    <div className="rounded-lg border border-border bg-card/70 p-4">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground">{label}</p>
        {icon}
      </div>
      <p className="mt-2 font-mono text-2xl font-semibold tabular-nums tracking-tight">{value}</p>
      <p className="mt-1 truncate text-[11px] text-muted-foreground">{sub}</p>
    </div>
  );
}

const iconClass = "size-4 text-muted-foreground";

/** Fleet KPIs, all computed by the API from stored states and latest readings. */
export function MetricCards({ overview }: { overview: DashboardOverview | null }) {
  const o = overview;
  const dash = "—";
  return (
    <section aria-label="Fleet summary" className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
      <Tile
        label="Total machines"
        value={o ? String(o.total_machines) : dash}
        sub={o ? `${o.states.offline} offline` : "loading"}
        icon={<Boxes className={iconClass} aria-hidden />}
      />
      <Tile
        label="Operational"
        value={o ? String(o.operational_machines) : dash}
        sub="reporting telemetry"
        icon={<Activity className={iconClass} aria-hidden />}
      />
      <Tile
        label="Warning"
        value={o ? String(o.warning_machines) : dash}
        sub={o ? `${o.states.degraded} degraded` : "loading"}
        icon={<AlertTriangle className={iconClass} aria-hidden />}
      />
      <Tile
        label="Critical"
        value={o ? String(o.critical_machines) : dash}
        sub="past an alarm limit"
        icon={<AlertOctagon className={iconClass} aria-hidden />}
      />
      <Tile
        label="Avg temperature"
        value={o?.average_temperature_c != null ? `${o.average_temperature_c.toFixed(1)} °C` : dash}
        sub="across reporting machines"
        icon={<Thermometer className={iconClass} aria-hidden />}
      />
      <Tile
        label="Total power"
        value={o?.total_power_kw != null ? `${o.total_power_kw.toFixed(1)} kW` : dash}
        sub="current draw, reporting machines"
        icon={<Zap className={iconClass} aria-hidden />}
      />
    </section>
  );
}
