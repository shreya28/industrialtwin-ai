"use client";

import { StateBadge } from "@/components/telemetry/state-badge";
import { MACHINE_STATES, MACHINE_TYPES, type MachineSummary } from "@/lib/api";
import { type Filters, formatMetric } from "@/lib/telemetry";
import { cn } from "@/lib/utils";

const timeFmt = new Intl.DateTimeFormat(undefined, {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

function Select({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: readonly string[];
  onChange: (v: string) => void;
}) {
  return (
    <label className="flex items-center gap-2 text-xs text-muted-foreground">
      {label}
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="h-8 rounded-md border border-input bg-background px-2 text-xs text-foreground capitalize focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        <option value="all">All</option>
        {options.map((o) => (
          <option key={o} value={o}>
            {o}
          </option>
        ))}
      </select>
    </label>
  );
}

export function MachineTable({
  machines,
  total,
  filters,
  onFiltersChange,
  selectedId,
  onSelect,
}: {
  machines: MachineSummary[];
  total: number;
  filters: Filters;
  onFiltersChange: (f: Filters) => void;
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  return (
    <section className="rounded-lg border border-border bg-card/70" aria-label="Machine status">
      <div className="flex flex-wrap items-center gap-3 border-b border-border p-3">
        <h2 className="mr-auto text-sm font-semibold">
          Machines{" "}
          <span className="font-mono text-xs font-normal text-muted-foreground">
            {machines.length}/{total}
          </span>
        </h2>
        <Select
          label="Type"
          value={filters.machineType}
          options={MACHINE_TYPES}
          onChange={(machineType) => onFiltersChange({ ...filters, machineType })}
        />
        <Select
          label="Status"
          value={filters.state}
          options={MACHINE_STATES}
          onChange={(state) => onFiltersChange({ ...filters, state })}
        />
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[760px] text-left text-sm">
          <thead className="text-[11px] uppercase tracking-wider text-muted-foreground">
            <tr className="border-b border-border">
              <th className="whitespace-nowrap px-3 py-2 font-medium">Machine ID</th>
              <th className="px-3 py-2 font-medium">Name</th>
              <th className="px-3 py-2 font-medium">Type</th>
              <th className="px-3 py-2 text-right font-medium">Temperature</th>
              <th className="px-3 py-2 text-right font-medium">Vibration</th>
              <th className="px-3 py-2 text-right font-medium">Power</th>
              <th className="px-3 py-2 font-medium">Status</th>
              <th className="whitespace-nowrap px-3 py-2 font-medium">Last update</th>
            </tr>
          </thead>
          <tbody>
            {machines.map((m) => {
              const selected = m.id === selectedId;
              const v = m.latest?.metrics;
              return (
                <tr
                  key={m.id}
                  onClick={() => onSelect(m.id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelect(m.id);
                    }
                  }}
                  tabIndex={0}
                  aria-selected={selected}
                  className={cn(
                    "cursor-pointer border-b border-border/60 outline-none last:border-0 hover:bg-secondary/50 focus-visible:bg-secondary/60",
                    selected && "bg-secondary/80",
                  )}
                >
                  <td className="px-3 py-2 font-mono text-xs">
                    <span className={cn(selected && "text-accent")}>{m.machine_id}</span>
                  </td>
                  <td className="max-w-[220px] truncate px-3 py-2" title={m.reasons[0] ?? m.name}>
                    {m.name}
                  </td>
                  <td className="px-3 py-2 capitalize text-muted-foreground">{m.machine_type}</td>
                  <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-xs tabular-nums">
                    {formatMetric("temperature_c", v?.temperature_c)}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-xs tabular-nums">
                    {formatMetric("vibration_mm_s", v?.vibration_mm_s)}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-xs tabular-nums">
                    {formatMetric("power_kw", v?.power_kw)}
                  </td>
                  <td className="px-3 py-2">
                    <StateBadge state={m.state} />
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 font-mono text-xs text-muted-foreground">
                    {m.last_reading_at ? (
                      <time dateTime={m.last_reading_at}>
                        {timeFmt.format(new Date(m.last_reading_at))}
                      </time>
                    ) : (
                      "never"
                    )}
                  </td>
                </tr>
              );
            })}
            {machines.length === 0 && (
              <tr>
                <td colSpan={8} className="px-3 py-8 text-center text-sm text-muted-foreground">
                  {total === 0
                    ? "No machines registered yet. Run the register_fleet script (see README)."
                    : "No machines match these filters."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
