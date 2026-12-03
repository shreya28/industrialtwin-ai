"use client";

import { AlertTriangle, CircleCheck, Siren, Wrench } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import {
  ErrorNote,
  PriorityChip,
  SeverityBadge,
  SimulatedChip,
  StatusChip,
} from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { useLiveStream, type LiveEvent } from "@/lib/live";
import {
  formatDate,
  formatDuration,
  ops,
  type Alert,
  type IncidentSummary,
  type TimelineItem,
  type WorkOrderSummary,
} from "@/lib/operations";

const KIND_ICON: Record<TimelineItem["kind"], typeof Siren> = {
  alert_raised: AlertTriangle,
  alert_resolved: CircleCheck,
  incident_opened: Siren,
  incident_status: Siren,
  work_order_created: Wrench,
  work_order_status: Wrench,
};
const PAGE = 15;

/** Alerts, incidents and the maintenance timeline for one machine (milestone 7). */
export function MachineOperationsSection({ machineId }: { machineId: string }) {
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [incidents, setIncidents] = useState<IncidentSummary[]>([]);
  const [orders, setOrders] = useState<WorkOrderSummary[]>([]);
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [total, setTotal] = useState(0);
  const [limit, setLimit] = useState(PAGE);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    (signal?: AbortSignal) =>
      Promise.all([
        ops.alerts.list({ machine_id: machineId, active: true, sort: "severity", limit: 20 }, signal),
        ops.incidents.list({ machine_id: machineId, open: true, limit: 20 }, signal),
        ops.workOrders.list({ machine_id: machineId, open: true, sort: "due_at", order: "asc", limit: 20 }, signal),
        ops.timeline(machineId, { limit }, signal),
      ]).then(
        ([a, i, w, t]) => {
          setAlerts(a.items);
          setIncidents(i.items);
          setOrders(w.items);
          setTimeline(t.items);
          setTotal(t.total);
          setError(null);
        },
        (e: unknown) => {
          if (!signal?.aborted) setError(e instanceof Error ? e.message : "Failed to load operations");
        },
      ),
    [machineId, limit],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  useLiveStream(useCallback((e: LiveEvent) => e.type === "alerts" && void load(), [load]));

  return (
    <div className="space-y-4">
      <ErrorNote error={error} />
      <div className="grid gap-4 lg:grid-cols-3">
        <div>
          <h4 className="mb-2 text-xs font-semibold">Active alerts ({alerts.length})</h4>
          <ul className="space-y-1.5">
            {alerts.map((a) => (
              <li key={a.id} className="rounded-md border border-border p-2 text-xs">
                <div className="flex flex-wrap items-center gap-1.5">
                  <SeverityBadge severity={a.severity} />
                  <StatusChip status={a.status} />
                  <SimulatedChip simulated={a.simulated} />
                </div>
                <Link
                  href={`/operations?tab=alerts&alert=${a.id}`}
                  className="mt-1 block font-medium hover:underline"
                >
                  {a.title}
                </Link>
                <p className="text-[11px] text-muted-foreground">for {formatDuration(a.duration_s)}</p>
              </li>
            ))}
            {alerts.length === 0 && <li className="text-xs text-muted-foreground">None.</li>}
          </ul>
        </div>
        <div>
          <h4 className="mb-2 text-xs font-semibold">Open incidents ({incidents.length})</h4>
          <ul className="space-y-1.5">
            {incidents.map((i) => (
              <li key={i.id} className="rounded-md border border-border p-2 text-xs">
                <div className="flex flex-wrap items-center gap-1.5">
                  <SeverityBadge severity={i.severity} />
                  <StatusChip status={i.status} />
                </div>
                <Link href={`/incidents/${i.id}`} className="mt-1 block font-medium hover:underline">
                  <span className="font-mono text-accent">INC-{i.number}</span> {i.title}
                </Link>
                <p className="text-[11px] text-muted-foreground">{i.assignee?.name ?? "Unassigned"}</p>
              </li>
            ))}
            {incidents.length === 0 && <li className="text-xs text-muted-foreground">None.</li>}
          </ul>
        </div>
        <div>
          <h4 className="mb-2 text-xs font-semibold">Open work orders ({orders.length})</h4>
          <ul className="space-y-1.5">
            {orders.map((w) => (
              <li key={w.id} className="rounded-md border border-border p-2 text-xs">
                <div className="flex flex-wrap items-center gap-1.5">
                  <PriorityChip priority={w.priority} />
                  <StatusChip status={w.status} />
                </div>
                <Link href={`/maintenance/${w.id}`} className="mt-1 block font-medium hover:underline">
                  <span className="font-mono text-accent">WO-{w.number}</span> {w.title}
                </Link>
                <p className={w.overdue ? "text-[11px] text-destructive" : "text-[11px] text-muted-foreground"}>
                  due {formatDate(w.due_at)}
                  {w.overdue && " · overdue"}
                </p>
              </li>
            ))}
            {orders.length === 0 && (
              <li className="text-xs text-muted-foreground">
                None. <Link href="/maintenance" className="text-accent hover:underline">Maintenance</Link>
              </li>
            )}
          </ul>
        </div>
      </div>

      <div>
        <h4 className="mb-2 text-xs font-semibold">Alert, incident and maintenance timeline</h4>
        {timeline.length === 0 ? (
          <p className="text-xs text-muted-foreground">No operational history for this machine yet.</p>
        ) : (
          <ol className="relative space-y-2 border-l border-border pl-4">
            {timeline.map((t) => {
              const Icon = KIND_ICON[t.kind];
              return (
                <li key={`${t.kind}-${t.entity_id}-${t.at}`} className="relative text-xs">
                  <Icon className="absolute -left-[23px] top-0.5 size-3.5 bg-card text-muted-foreground" aria-hidden />
                  <Link href={t.link} className="font-medium hover:underline">
                    {t.title}
                  </Link>
                  <span className="text-muted-foreground"> · {formatDate(t.at)}</span>
                  {t.detail && <p className="line-clamp-2 text-[11px] text-muted-foreground">{t.detail}</p>}
                </li>
              );
            })}
          </ol>
        )}
        {total > timeline.length && (
          <Button size="xs" variant="outline" className="mt-2" onClick={() => setLimit((l) => Math.min(100, l + PAGE))}>
            Show more ({total - timeline.length} older)
          </Button>
        )}
      </div>
    </div>
  );
}
