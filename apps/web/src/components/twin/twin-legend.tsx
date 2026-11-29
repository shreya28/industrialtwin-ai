import { STATE_ICON } from "@/components/telemetry/state-badge";
import {
  MACHINE_STATES,
  type MachineState,
  type MachineSummary,
  type RiskLevel,
  type AnomalyStatus,
} from "@/lib/api";
import { STATUS_META } from "@/lib/anomalies";
import { RISK_COLOR } from "@/lib/predictions";
import { STATE_COLOR, STATE_LABEL } from "@/lib/status";
import { METRIC_META } from "@/lib/telemetry";
import {
  NO_DATA_BODY,
  SEQUENTIAL_RAMP,
  valueAtRatio,
  type ViewMode,
  WARN_POSITION,
} from "@/lib/twin";
import type { Limit } from "@/lib/api";

const STATE_HELP: Record<MachineState, string> = {
  normal: "within limits",
  degraded: "approaching a warning limit",
  warning: "past a warning limit / sensor silent",
  critical: "past an alarm limit",
  offline: "no telemetry for 10 s",
};

function StateLegend({ counts }: { counts: Record<MachineState, number> }) {
  return (
    <ul className="space-y-1.5">
      {MACHINE_STATES.map((s) => {
        const Icon = STATE_ICON[s];
        return (
          <li key={s} className="flex items-center gap-2 text-xs">
            <Icon
              className="size-3.5 shrink-0"
              style={{ color: STATE_COLOR[s] }}
              aria-hidden
            />
            <span className="w-16 font-medium">{STATE_LABEL[s]}</span>
            <span className="flex-1 truncate text-muted-foreground">
              {STATE_HELP[s]}
            </span>
            <span className="font-mono tabular-nums text-muted-foreground">
              {counts[s]}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

function RiskLegend({
  machines,
  risks,
}: {
  machines: MachineSummary[];
  risks: Record<string, RiskLevel>;
}) {
  const counts: Record<RiskLevel | "none", number> = {
    low: 0,
    elevated: 0,
    high: 0,
    none: 0,
  };
  for (const m of machines)
    counts[m.state === "offline" ? "none" : (risks[m.id] ?? "none")] += 1;
  const rows: {
    key: RiskLevel | "none";
    color: string;
    label: string;
    help: string;
  }[] = [
    {
      key: "high",
      color: RISK_COLOR.high,
      label: "High",
      help: "above the model's alert threshold",
    },
    {
      key: "elevated",
      color: RISK_COLOR.elevated,
      label: "Elevated",
      help: "early warning (≤ 20% false alarms)",
    },
    {
      key: "low",
      color: RISK_COLOR.low,
      label: "Low",
      help: "no failure expected within 24 h",
    },
    {
      key: "none",
      color: NO_DATA_BODY,
      label: "No prediction",
      help: "offline or < 30 min of data",
    },
  ];
  return (
    <div>
      <p className="mb-1.5 text-[11px] text-muted-foreground">
        Body colour: predicted failure risk within 24 h (models trained on
        simulated data)
      </p>
      <ul className="space-y-1.5">
        {rows.map((r) => (
          <li key={r.key} className="flex items-center gap-2 text-xs">
            <span
              className="size-3 shrink-0 rounded-sm"
              style={{ backgroundColor: r.color }}
              aria-hidden
            />
            <span className="w-24 font-medium">{r.label}</span>
            <span className="flex-1 truncate text-muted-foreground">
              {r.help}
            </span>
            <span className="font-mono tabular-nums text-muted-foreground">
              {counts[r.key]}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function AnomalyLegend({
  machines,
  anomalies,
}: {
  machines: MachineSummary[];
  anomalies: Record<string, AnomalyStatus>;
}) {
  const keys = [
    "unseen_pattern",
    "uncertain",
    "known_fault",
    "known_operating",
  ] as const;
  const counts: Record<string, number> = { none: 0 };
  for (const k of keys) counts[k] = 0;
  for (const m of machines) {
    const st = m.state === "offline" ? undefined : anomalies[m.id];
    counts[st ?? "none"] += 1;
  }
  return (
    <div>
      <p className="mb-1.5 text-[11px] text-muted-foreground">
        Body colour: anomaly status (multivariate detectors vs normal behaviour
        at this load)
      </p>
      <ul className="space-y-1.5">
        {keys.map((k) => (
          <li key={k} className="flex items-center gap-2 text-xs">
            <span
              className="size-3 shrink-0 rounded-sm"
              style={{ backgroundColor: STATUS_META[k].color }}
              aria-hidden
            />
            <span className="w-32 font-medium">{STATUS_META[k].label}</span>
            <span className="flex-1 truncate text-muted-foreground">
              {STATUS_META[k].help}
            </span>
            <span className="font-mono tabular-nums text-muted-foreground">
              {counts[k]}
            </span>
          </li>
        ))}
        <li className="flex items-center gap-2 text-xs">
          <span
            className="size-3 shrink-0 rounded-sm"
            style={{ backgroundColor: NO_DATA_BODY }}
            aria-hidden
          />
          <span className="w-32 font-medium">Not assessed</span>
          <span className="flex-1 truncate text-muted-foreground">
            offline or no anomaly model
          </span>
          <span className="font-mono tabular-nums text-muted-foreground">
            {counts.none}
          </span>
        </li>
      </ul>
    </div>
  );
}

function fmt(v: number | null, digits: number) {
  return v === null ? "—" : v.toFixed(digits);
}

function ScaleLegend({
  metric,
  selected,
  limit,
}: {
  metric: "temperature_c" | "vibration_mm_s";
  selected: MachineSummary | null;
  limit: Limit | undefined;
}) {
  const meta = METRIC_META[metric];
  const gradient = `linear-gradient(to right, ${SEQUENTIAL_RAMP.join(", ")})`;
  const at = (r: number) => (limit ? valueAtRatio(r, limit) : null);
  const digits = metric === "temperature_c" ? 0 : 1;
  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        {meta.label}, relative to each machine&apos;s own limits
      </p>
      <div className="relative">
        <div
          className="h-3 rounded-sm"
          style={{ background: gradient }}
          aria-hidden
        />
        {/* Tick marks at the warning (2/3) and alarm (end) positions */}
        <span
          className="absolute top-0 h-3 w-px bg-foreground/80"
          style={{ left: `${WARN_POSITION * 100}%` }}
          aria-hidden
        />
      </div>
      <div className="relative h-8 font-mono text-[10px] text-muted-foreground">
        <span className="absolute left-0">low</span>
        <span
          className="absolute -translate-x-1/2 text-center"
          style={{ left: `${WARN_POSITION * 100}%` }}
        >
          warning
          {selected && (
            <span className="block text-foreground">
              {fmt(at(WARN_POSITION), digits)} {meta.unit}
            </span>
          )}
        </span>
        <span className="absolute right-0 text-right">
          alarm
          {selected && (
            <span className="block text-foreground">
              {fmt(at(1), digits)} {meta.unit}
            </span>
          )}
        </span>
      </div>
      <p className="flex items-center gap-2 text-[11px] text-muted-foreground">
        <span
          className="inline-block size-3 rounded-sm"
          style={{ background: NO_DATA_BODY }}
          aria-hidden
        />
        no data / offline
        {selected ? (
          <span className="ml-auto font-mono">
            values for {selected.machine_id}
          </span>
        ) : (
          <span className="ml-auto">select a machine for its values</span>
        )}
      </p>
    </div>
  );
}

export function TwinLegend({
  mode,
  machines,
  risks,
  anomalies,
  selected,
  selectedLimits,
}: {
  mode: ViewMode;
  machines: MachineSummary[];
  risks: Record<string, RiskLevel>;
  anomalies: Record<string, AnomalyStatus>;
  selected: MachineSummary | null;
  selectedLimits: Partial<Record<string, Limit>> | undefined;
}) {
  const counts = Object.fromEntries(
    MACHINE_STATES.map((s) => [s, 0]),
  ) as Record<MachineState, number>;
  for (const m of machines) counts[m.state] += 1;

  return (
    <section aria-label="Legend" className="space-y-3">
      {(mode === "temperature" || mode === "vibration") && (
        <ScaleLegend
          metric={mode === "temperature" ? "temperature_c" : "vibration_mm_s"}
          selected={selected}
          limit={
            selectedLimits?.[
              mode === "temperature" ? "temperature_c" : "vibration_mm_s"
            ]
          }
        />
      )}
      {mode === "risk" && <RiskLegend machines={machines} risks={risks} />}
      {mode === "anomalies" && (
        <AnomalyLegend machines={machines} anomalies={anomalies} />
      )}
      <div>
        {mode !== "health" && (
          <p className="mb-1.5 text-[11px] text-muted-foreground">
            Status beacons and floor rings
          </p>
        )}
        <StateLegend counts={counts} />
      </div>
    </section>
  );
}
