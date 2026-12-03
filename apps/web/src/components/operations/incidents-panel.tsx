"use client";

import { ArrowDownUp, Plus, Search } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { useDebounced } from "@/components/operations/alerts-panel";
import {
  ErrorNote,
  Field,
  Input,
  Pager,
  Select,
  SeverityBadge,
  StatusChip,
  TextArea,
  useAction,
  UserSelect,
  useUsers,
} from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { api, type MachineSummary } from "@/lib/api";
import {
  formatDate,
  formatDuration,
  INCIDENT_STATUSES,
  ops,
  SEVERITIES,
  SEVERITY_META,
  STATUS_LABEL,
  type IncidentSummary,
  type Severity,
} from "@/lib/operations";

const LIMIT = 20;

export function useMachineList(): MachineSummary[] {
  const [machines, setMachines] = useState<MachineSummary[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    api.machines(controller.signal).then((p) => setMachines(p.items), () => undefined);
    return () => controller.abort();
  }, []);
  return machines;
}

function NewIncident({ onDone }: { onDone: () => void }) {
  const router = useRouter();
  const machines = useMachineList();
  const { users } = useUsers();
  const { busy, error, run } = useAction();
  const [assetId, setAssetId] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [severity, setSeverity] = useState<Severity>("warning");
  const [assignee, setAssignee] = useState<string | null>(null);

  return (
    <form
      className="grid gap-3 rounded-lg border border-border bg-card/70 p-3 sm:grid-cols-2 lg:grid-cols-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const created = await run(() =>
          ops.incidents.create({
            asset_id: assetId,
            title: title.trim(),
            description: description.trim(),
            severity,
            assignee_id: assignee,
          }),
        );
        if (created) {
          onDone();
          router.push(`/incidents/${created.id}`);
        }
      }}
    >
      <Field label="Machine">
        <Select required value={assetId} onChange={(e) => setAssetId(e.target.value)}>
          <option value="">Choose…</option>
          {machines.map((m) => (
            <option key={m.id} value={m.id}>
              {m.machine_id} · {m.name}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Title" className="sm:col-span-1 lg:col-span-2">
        <Input required minLength={3} maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} />
      </Field>
      <Field label="Severity">
        <Select value={severity} onChange={(e) => setSeverity(e.target.value as Severity)}>
          {SEVERITIES.map((s) => (
            <option key={s} value={s}>
              {SEVERITY_META[s].label}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Description" className="sm:col-span-2 lg:col-span-3">
        <TextArea maxLength={5000} value={description} onChange={(e) => setDescription(e.target.value)} />
      </Field>
      <div className="flex flex-col gap-2">
        <Field label="Assignee">
          <UserSelect users={users} value={assignee} onChange={setAssignee} />
        </Field>
        <Button type="submit" disabled={busy || !assetId || title.trim().length < 3}>
          Open incident
        </Button>
      </div>
      <div className="sm:col-span-2 lg:col-span-4">
        <ErrorNote error={error} />
      </div>
    </form>
  );
}

export function IncidentsPanel({ refreshKey, onChanged }: { refreshKey: number; onChanged: () => void }) {
  const { can } = useAuth();
  const [state, setState] = useState("open");
  const [severity, setSeverity] = useState("");
  const [search, setSearch] = useState("");
  const q = useDebounced(search);
  const [sort, setSort] = useState("opened_at");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [offset, setOffset] = useState(0);
  const [creating, setCreating] = useState(false);
  const [data, setData] = useState<{ items: IncidentSummary[]; total: number } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    (signal?: AbortSignal) => {
      const filter =
        state === "open" ? { open: true } : state === "all" ? {} : { status: [state] };
      ops.incidents
        .list(
          { ...filter, severity: severity ? [severity] : undefined, q, sort, order, limit: LIMIT, offset },
          signal,
        )
        .then(
          (p) => {
            setData(p);
            setError(null);
          },
          (e: unknown) => {
            if (!signal?.aborted) setError(e instanceof Error ? e.message : "Failed to load incidents");
          },
        );
    },
    [state, severity, q, sort, order, offset],
  );

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
  }, [load, refreshKey]);

  const filter = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setOffset(0);
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Status">
          <Select value={state} onChange={(e) => filter(setState)(e.target.value)}>
            <option value="open">Open (not resolved)</option>
            {INCIDENT_STATUSES.map((s) => (
              <option key={s} value={s}>
                {STATUS_LABEL[s]}
              </option>
            ))}
            <option value="all">All</option>
          </Select>
        </Field>
        <Field label="Severity">
          <Select value={severity} onChange={(e) => filter(setSeverity)(e.target.value)}>
            <option value="">All</option>
            {SEVERITIES.map((s) => (
              <option key={s} value={s}>
                {SEVERITY_META[s].label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Search" className="min-w-40 flex-1">
          <span className="relative">
            <Search className="pointer-events-none absolute left-2 top-2 size-4 text-muted-foreground" aria-hidden />
            <Input
              className="w-full pl-7"
              placeholder="Title, machine or INC-12"
              value={search}
              onChange={(e) => filter(setSearch)(e.target.value)}
              maxLength={100}
            />
          </span>
        </Field>
        <Field label="Sort">
          <span className="flex gap-1">
            <Select value={sort} onChange={(e) => filter(setSort)(e.target.value)}>
              <option value="opened_at">Opened</option>
              <option value="updated_at">Last updated</option>
              <option value="severity">Severity</option>
              <option value="number">Number</option>
            </Select>
            <Button
              size="icon"
              variant="outline"
              aria-label={`Order: ${order === "desc" ? "descending" : "ascending"}`}
              onClick={() => filter(setOrder)(order === "desc" ? "asc" : "desc")}
            >
              <ArrowDownUp />
            </Button>
          </span>
        </Field>
        {can("incidents.create") && (
          <Button variant={creating ? "secondary" : "default"} onClick={() => setCreating((c) => !c)}>
            <Plus /> New incident
          </Button>
        )}
      </div>
      {creating && (
        <NewIncident
          onDone={() => {
            setCreating(false);
            onChanged();
          }}
        />
      )}
      <ErrorNote error={error} />

      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full min-w-[820px] text-left text-xs">
          <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">Incident</th>
              <th className="px-3 py-2 font-medium">Severity</th>
              <th className="px-3 py-2 font-medium">Status</th>
              <th className="px-3 py-2 font-medium">Assignee</th>
              <th className="px-3 py-2 font-medium">Opened</th>
              <th className="px-3 py-2 font-medium" title="Time to acknowledge / time to resolve">
                Ack / resolve
              </th>
              <th className="px-3 py-2 font-medium">Open for</th>
            </tr>
          </thead>
          <tbody>
            {data?.items.map((i) => (
              <tr key={i.id} className="border-t border-border align-top hover:bg-secondary/30">
                <td className="px-3 py-2">
                  <Link href={`/incidents/${i.id}`} className="font-medium hover:underline">
                    <span className="font-mono text-accent">INC-{i.number}</span> {i.title}
                  </Link>
                  <p className="mt-0.5 text-[11px] text-muted-foreground">
                    <Link href={`/machines/${i.asset_id}`} className="font-mono hover:text-foreground">
                      {i.machine_tag}
                    </Link>{" "}
                    · {i.alert_count} alert{i.alert_count === 1 ? "" : "s"}
                  </p>
                </td>
                <td className="px-3 py-2">
                  <SeverityBadge severity={i.severity} />
                </td>
                <td className="px-3 py-2">
                  <StatusChip status={i.status} />
                </td>
                <td className="px-3 py-2">
                  {i.assignee?.name ?? <span className="text-muted-foreground">Unassigned</span>}
                </td>
                <td className="px-3 py-2 text-muted-foreground">{formatDate(i.opened_at)}</td>
                <td className="px-3 py-2 font-mono tabular-nums">
                  {formatDuration(i.time_to_acknowledge_s)} / {formatDuration(i.time_to_resolve_s)}
                </td>
                <td className="px-3 py-2 font-mono tabular-nums">
                  {i.resolved_at ? "—" : formatDuration(i.open_duration_s)}
                </td>
              </tr>
            ))}
            {data && data.items.length === 0 && (
              <tr>
                <td colSpan={7} className="px-3 py-6 text-center text-muted-foreground">
                  No incidents match these filters.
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
