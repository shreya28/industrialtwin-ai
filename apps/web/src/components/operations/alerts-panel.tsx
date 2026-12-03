"use client";

import { ArrowDownUp, ExternalLink, RefreshCw, Search } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import {
  ErrorNote,
  Field,
  Input,
  Pager,
  Select,
  SeverityBadge,
  SimulatedChip,
  StatusChip,
  useAction,
  UserSelect,
  useUsers,
} from "@/components/operations/shared";
import { useAuth } from "@/components/auth/auth-provider";
import { AskCopilot } from "@/components/copilot/ask-copilot";
import { Button } from "@/components/ui/button";
import {
  ALERT_RULES,
  formatDate,
  formatDuration,
  ops,
  RULE_LABEL,
  SEVERITIES,
  SEVERITY_META,
  type Alert,
  type IncidentSummary,
} from "@/lib/operations";
import { cn } from "@/lib/utils";

const LIMIT = 20;
const STATUS_FILTERS = [
  { value: "unresolved", label: "Unresolved", params: { active: true } },
  { value: "active", label: "Active (not acknowledged)", params: { status: ["active"] } },
  { value: "acknowledged", label: "Acknowledged", params: { status: ["acknowledged"] } },
  { value: "resolved", label: "Resolved", params: { status: ["resolved"] } },
  { value: "all", label: "All", params: {} },
] as const;

export function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

function AlertDetail({ alert, onChanged }: { alert: Alert; onChanged: () => void }) {
  const { can } = useAuth();
  const { users } = useUsers();
  const { busy, error, run } = useAction();
  const [note, setNote] = useState("");
  const [assignee, setAssignee] = useState<string | null>(null);
  const [openIncidents, setOpenIncidents] = useState<IncidentSummary[]>([]);
  const [linkTo, setLinkTo] = useState("");

  useEffect(() => {
    if (alert.incident || alert.status === "resolved") return;
    const controller = new AbortController();
    ops.incidents
      .list({ machine_id: alert.asset_id, open: true, limit: 50 }, controller.signal)
      .then((p) => setOpenIncidents(p.items), () => undefined);
    return () => controller.abort();
  }, [alert]);

  const act = async (fn: () => Promise<unknown>) => {
    if ((await run(fn)) !== undefined) {
      setNote("");
      onChanged();
    }
  };

  return (
    <div className="space-y-3 bg-secondary/20 px-3 py-3 text-xs">
      <div className="grid gap-3 md:grid-cols-2">
        <div>
          <p className="mb-1 text-[11px] text-muted-foreground">What happened</p>
          <p className="whitespace-pre-line">{alert.description}</p>
        </div>
        <div>
          <p className="mb-1 text-[11px] text-muted-foreground">Recommended action</p>
          <p>{alert.recommended_action}</p>
        </div>
      </div>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-[11px] sm:grid-cols-4">
        <div>
          <dt className="text-muted-foreground">Source</dt>
          <dd>
            {alert.source_link ? (
              <Link href={alert.source_link} className="inline-flex items-center gap-1 text-accent hover:underline">
                {RULE_LABEL[alert.rule]} <ExternalLink className="size-3" aria-hidden />
              </Link>
            ) : (
              RULE_LABEL[alert.rule]
            )}
          </dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Peak severity</dt>
          <dd>{SEVERITY_META[alert.peak_severity].label}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Occurrences</dt>
          <dd>{alert.occurrences}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Data</dt>
          <dd>{alert.simulated ? "Simulated telemetry" : "Real readings"}</dd>
        </div>
        {alert.acknowledged_at && (
          <div className="col-span-2">
            <dt className="text-muted-foreground">Acknowledged</dt>
            <dd>
              {formatDate(alert.acknowledged_at)}
              {alert.acknowledged_by ? ` by ${alert.acknowledged_by.name}` : ""}
            </dd>
          </div>
        )}
        {alert.cleared_since && alert.status !== "resolved" && (
          <div className="col-span-2">
            <dt className="text-muted-foreground">Condition cleared</dt>
            <dd>since {formatDate(alert.cleared_since)}; resolves automatically if it stays clear</dd>
          </div>
        )}
        {alert.resolved_at && (
          <div className="col-span-2">
            <dt className="text-muted-foreground">Resolved</dt>
            <dd>
              {formatDate(alert.resolved_at)} ({alert.resolution === "manual" ? "by hand" : "condition cleared"})
            </dd>
          </div>
        )}
      </dl>

      {alert.status !== "resolved" && !can("alerts.respond") && (
        <p className="border-t border-border pt-3 text-[11px] text-muted-foreground">
          Your role can view alerts but not acknowledge or resolve them.
        </p>
      )}
      {alert.status !== "resolved" && can("alerts.respond") && (
        <div className="flex flex-wrap items-end gap-2 border-t border-border pt-3">
          <Field label="Note (optional)" className="min-w-48 flex-1">
            <Input value={note} onChange={(e) => setNote(e.target.value)} maxLength={2000} />
          </Field>
          {alert.status === "active" && (
            <Button size="sm" disabled={busy} onClick={() => act(() => ops.alerts.acknowledge(alert.id, note))}>
              Acknowledge
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            title="Close by hand (e.g. a false alarm). If the condition is still present, a new alert is raised."
            onClick={() => act(() => ops.alerts.resolve(alert.id, note))}
          >
            Resolve
          </Button>
        </div>
      )}

      {!alert.incident && alert.status !== "resolved" && can("incidents.create") && (
        <div className="flex flex-wrap items-end gap-2 border-t border-border pt-3">
          {can("incidents.assign") && (
            <Field label="Assign incident to">
              <UserSelect users={users} value={assignee} onChange={setAssignee} />
            </Field>
          )}
          <Button
            size="sm"
            variant="secondary"
            disabled={busy}
            onClick={() => act(() => ops.alerts.toIncident(alert.id, { assignee_id: assignee }))}
          >
            Open incident
          </Button>
          {openIncidents.length > 0 && can("incidents.manage") && (
            <>
              <span className="pb-1.5 text-muted-foreground">or</span>
              <Field label="Link to open incident">
                <Select value={linkTo} onChange={(e) => setLinkTo(e.target.value)}>
                  <option value="">Choose…</option>
                  {openIncidents.map((i) => (
                    <option key={i.id} value={i.id}>
                      INC-{i.number}: {i.title}
                    </option>
                  ))}
                </Select>
              </Field>
              <Button
                size="sm"
                variant="outline"
                disabled={busy || !linkTo}
                onClick={() => act(() => ops.alerts.toIncident(alert.id, { incident_id: linkTo }))}
              >
                Link
              </Button>
            </>
          )}
        </div>
      )}
      <ErrorNote error={error} />
    </div>
  );
}

export function AlertsPanel({
  refreshKey,
  focusId,
  onChanged,
}: {
  refreshKey: number;
  focusId: string | null;
  onChanged: () => void;
}) {
  const { can } = useAuth();
  const canEvaluate = can("platform.control");
  // A deep link to one alert (?alert=id) shows every status so a resolved one is found;
  // the parent remounts this panel when the focused alert changes.
  const [statusFilter, setStatusFilter] = useState<(typeof STATUS_FILTERS)[number]["value"]>(
    focusId ? "all" : "unresolved",
  );
  const [severity, setSeverity] = useState("");
  const [rule, setRule] = useState("");
  const [search, setSearch] = useState("");
  const q = useDebounced(search);
  const [sort, setSort] = useState("last_seen_at");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ items: Alert[]; total: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(focusId);
  const evaluate = useAction();

  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setOffset(0);
  };

  const load = useCallback(
    (signal?: AbortSignal) => {
      const filter = STATUS_FILTERS.find((f) => f.value === statusFilter)?.params ?? {};
      ops.alerts
        .list(
          {
            ...filter,
            severity: severity ? [severity] : undefined,
            rule: rule || undefined,
            q,
            sort,
            order,
            limit: LIMIT,
            offset,
          },
          signal,
        )
        .then(
          (p) => {
            setData(p);
            setError(null);
          },
          (e: unknown) => {
            if (!signal?.aborted) setError(e instanceof Error ? e.message : "Failed to load alerts");
          },
        );
    },
    [statusFilter, severity, rule, q, sort, order, offset],
  );

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
  }, [load, refreshKey]);

  const changed = () => {
    load();
    onChanged();
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Status">
          <Select value={statusFilter} onChange={(e) => reset(setStatusFilter)(e.target.value as typeof statusFilter)}>
            {STATUS_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Severity">
          <Select value={severity} onChange={(e) => reset(setSeverity)(e.target.value)}>
            <option value="">All</option>
            {SEVERITIES.map((s) => (
              <option key={s} value={s}>
                {SEVERITY_META[s].label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Source">
          <Select value={rule} onChange={(e) => reset(setRule)(e.target.value)}>
            <option value="">All</option>
            {ALERT_RULES.map((r) => (
              <option key={r} value={r}>
                {RULE_LABEL[r]}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Search" className="min-w-40 flex-1">
          <span className="relative">
            <Search className="pointer-events-none absolute left-2 top-2 size-4 text-muted-foreground" aria-hidden />
            <Input
              className="w-full pl-7"
              placeholder="Title or machine"
              value={search}
              onChange={(e) => reset(setSearch)(e.target.value)}
              maxLength={100}
            />
          </span>
        </Field>
        <Field label="Sort">
          <span className="flex gap-1">
            <Select value={sort} onChange={(e) => reset(setSort)(e.target.value)}>
              <option value="last_seen_at">Last seen</option>
              <option value="first_seen_at">First seen</option>
              <option value="severity">Severity</option>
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
        {canEvaluate && (
        <Button
          variant="outline"
          disabled={evaluate.busy}
          title="Run the alert engine now (it also runs every 15 s)"
          onClick={async () => {
            if ((await evaluate.run(() => ops.alerts.evaluate())) !== undefined) changed();
          }}
        >
          <RefreshCw className={cn(evaluate.busy && "animate-spin")} /> Evaluate now
        </Button>
        )}
      </div>
      <ErrorNote error={error ?? evaluate.error} />

      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full min-w-[760px] text-left text-xs">
          <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">Severity</th>
              <th className="px-3 py-2 font-medium">Alert</th>
              <th className="px-3 py-2 font-medium">Status</th>
              <th className="px-3 py-2 font-medium">First seen</th>
              <th className="px-3 py-2 font-medium">Duration</th>
              <th className="px-3 py-2 font-medium">Incident</th>
            </tr>
          </thead>
          <tbody>
            {data?.items.map((a) => {
              const open = expanded === a.id;
              return (
                <AlertRow key={a.id} alert={a} open={open} onToggle={() => setExpanded(open ? null : a.id)}>
                  {open && <AlertDetail alert={a} onChanged={changed} />}
                </AlertRow>
              );
            })}
            {data && data.items.length === 0 && (
              <tr>
                <td colSpan={6} className="px-3 py-6 text-center text-muted-foreground">
                  No alerts match these filters.
                </td>
              </tr>
            )}
            {!data && !error && (
              <tr>
                <td colSpan={6} className="px-3 py-6 text-center text-muted-foreground">
                  Loading alerts…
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

function AlertRow({
  alert: a,
  open,
  onToggle,
  children,
}: {
  alert: Alert;
  open: boolean;
  onToggle: () => void;
  children: React.ReactNode;
}) {
  return (
    <>
      <tr
        className={cn(
          "cursor-pointer border-t border-border align-top hover:bg-secondary/30",
          open && "bg-secondary/30",
        )}
        onClick={onToggle}
      >
        <td className="px-3 py-2">
          <SeverityBadge severity={a.severity} />
        </td>
        <td className="px-3 py-2">
          <button
            type="button"
            className="text-left font-medium hover:underline"
            aria-expanded={open}
            onClick={(e) => {
              e.stopPropagation();
              onToggle();
            }}
          >
            {a.title}
          </button>
          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
            <Link
              href={`/machines/${a.asset_id}`}
              className="font-mono hover:text-foreground"
              onClick={(e) => e.stopPropagation()}
            >
              {a.machine_tag}
            </Link>
            <span>· {RULE_LABEL[a.rule]}</span>
            <SimulatedChip simulated={a.simulated} />
            <AskCopilot
              size="xs"
              variant="ghost"
              label="Explain"
              context={{ alert_id: a.id, machine_id: a.asset_id, page: "alert" }}
              question={`Why is ${a.machine_tag} raising this ${RULE_LABEL[a.rule].toLowerCase()} alert, and what should I check?`}
            />
          </div>
        </td>
        <td className="px-3 py-2">
          <StatusChip status={a.status} />
        </td>
        <td className="px-3 py-2 text-muted-foreground">{formatDate(a.first_seen_at)}</td>
        <td className="px-3 py-2 font-mono tabular-nums">{formatDuration(a.duration_s)}</td>
        <td className="px-3 py-2">
          {a.incident ? (
            <Link
              href={`/incidents/${a.incident.id}`}
              className="font-mono text-accent hover:underline"
              onClick={(e) => e.stopPropagation()}
            >
              INC-{a.incident.number}
            </Link>
          ) : (
            <span className="text-muted-foreground">—</span>
          )}
        </td>
      </tr>
      {open && (
        <tr className="border-t border-border/60">
          <td colSpan={6} className="p-0">
            {children}
          </td>
        </tr>
      )}
    </>
  );
}
