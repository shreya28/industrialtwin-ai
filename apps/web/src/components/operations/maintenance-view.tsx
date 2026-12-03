"use client";

import { ArrowDownUp, Plus, Search, Sparkles } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { useDebounced } from "@/components/operations/alerts-panel";
import { useMachineList } from "@/components/operations/incidents-panel";
import {
  ErrorNote,
  Field,
  Input,
  Pager,
  PriorityChip,
  Select,
  SimulatedChip,
  StatusChip,
  TextArea,
  useAction,
  UserSelect,
  useUsers,
} from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import {
  formatDate,
  fromLocalInput,
  ops,
  PRIORITIES,
  PRIORITY_LABEL,
  STATUS_LABEL,
  WORK_ORDER_STATUSES,
  type MaintenanceRecommendation,
  type Priority,
  type User,
  type WorkOrderSummary,
} from "@/lib/operations";
import { cn } from "@/lib/utils";

const LIMIT = 20;
const KIND_LABEL: Record<MaintenanceRecommendation["kind"], string> = {
  wear: "Wear / remaining life",
  failure_risk: "Sustained failure risk",
  anomaly: "Known fault pattern",
};

function RecommendationCard({
  rec,
  users,
  onCreated,
}: {
  rec: MaintenanceRecommendation;
  users: User[];
  onCreated: () => void;
}) {
  const [assignee, setAssignee] = useState<string | null>(null);
  const { busy, error, run } = useAction();
  const { can } = useAuth();
  return (
    <li className="space-y-2 rounded-lg border border-border bg-card/70 p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <PriorityChip priority={rec.priority} />
        <Link href={`/machines/${rec.asset_id}#predictions`} className="font-mono hover:underline">
          {rec.machine_tag}
        </Link>
        <span className="text-muted-foreground">{KIND_LABEL[rec.kind]}</span>
        <SimulatedChip simulated={rec.simulated} />
        <span className="ml-auto text-muted-foreground">due by {formatDate(rec.due_at)}</span>
      </div>
      <p className="font-medium">{rec.title}</p>
      <p className="text-muted-foreground">{rec.issue}</p>
      <p>
        <span className="text-muted-foreground">Recommended: </span>
        {rec.recommended_action}
      </p>
      {can("work_orders.manage") && (
      <div className="flex flex-wrap items-end gap-2 border-t border-border pt-2">
        {can("work_orders.assign") && (
          <Field label="Technician">
            <UserSelect users={users} value={assignee} onChange={setAssignee} />
          </Field>
        )}
        <Button
          size="sm"
          disabled={busy}
          onClick={async () => {
            const created = await run(() =>
              ops.workOrders.create({
                asset_id: rec.asset_id,
                title: rec.title,
                issue: rec.issue,
                recommended_action: rec.recommended_action,
                priority: rec.priority,
                due_at: rec.due_at,
                prediction_id: rec.prediction_id,
                recommendation_key: rec.key,
                evidence: rec.evidence,
                assignee_id: assignee,
              }),
            );
            if (created) onCreated();
          }}
        >
          Create work order
        </Button>
      </div>
      )}
      <ErrorNote error={error} />
    </li>
  );
}

function NewWorkOrder({ users, onDone }: { users: User[]; onDone: () => void }) {
  const router = useRouter();
  const machines = useMachineList();
  const { busy, error, run } = useAction();
  const [assetId, setAssetId] = useState("");
  const [title, setTitle] = useState("");
  const [issue, setIssue] = useState("");
  const [action, setAction] = useState("");
  const [priority, setPriority] = useState<Priority>("medium");
  const [due, setDue] = useState("");
  const [assignee, setAssignee] = useState<string | null>(null);
  return (
    <form
      className="grid gap-3 rounded-lg border border-border bg-card/70 p-3 sm:grid-cols-2 lg:grid-cols-4"
      onSubmit={async (e) => {
        e.preventDefault();
        const created = await run(() =>
          ops.workOrders.create({
            asset_id: assetId,
            title: title.trim(),
            issue: issue.trim(),
            recommended_action: action.trim(),
            priority,
            due_at: fromLocalInput(due),
            assignee_id: assignee,
          }),
        );
        if (created) {
          onDone();
          router.push(`/maintenance/${created.id}`);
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
      <Field label="Title" className="lg:col-span-3">
        <Input required minLength={3} maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} />
      </Field>
      <Field label="Issue" className="sm:col-span-2">
        <TextArea required maxLength={5000} value={issue} onChange={(e) => setIssue(e.target.value)} />
      </Field>
      <Field label="Maintenance to do" className="sm:col-span-2">
        <TextArea required maxLength={5000} value={action} onChange={(e) => setAction(e.target.value)} />
      </Field>
      <Field label="Priority">
        <Select value={priority} onChange={(e) => setPriority(e.target.value as Priority)}>
          {PRIORITIES.map((p) => (
            <option key={p} value={p}>
              {PRIORITY_LABEL[p]}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Due">
        <Input type="datetime-local" value={due} onChange={(e) => setDue(e.target.value)} />
      </Field>
      <Field label="Technician">
        <UserSelect users={users} value={assignee} onChange={setAssignee} />
      </Field>
      <div className="flex items-end">
        <Button
          type="submit"
          disabled={busy || !assetId || title.trim().length < 3 || !issue.trim() || !action.trim()}
        >
          Create work order
        </Button>
      </div>
      <div className="sm:col-span-2 lg:col-span-4">
        <ErrorNote error={error} />
      </div>
    </form>
  );
}

export function MaintenanceView() {
  const { can } = useAuth();
  const { users } = useUsers();
  const [recs, setRecs] = useState<MaintenanceRecommendation[] | null>(null);
  const [recError, setRecError] = useState<string | null>(null);
  const [state, setState] = useState("open");
  const [priority, setPriority] = useState("");
  const [assignee, setAssignee] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const q = useDebounced(search);
  const [sort, setSort] = useState("due_at");
  const [order, setOrder] = useState<"asc" | "desc">("asc");
  const [offset, setOffset] = useState(0);
  const [creating, setCreating] = useState(false);
  const [data, setData] = useState<{ items: WorkOrderSummary[]; total: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const refresh = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    ops.workOrders.recommendations(undefined, controller.signal).then(
      (r) => {
        setRecs(r);
        setRecError(null);
      },
      (e: unknown) => {
        if (!controller.signal.aborted) setRecError(e instanceof Error ? e.message : "Failed to load");
      },
    );
    return () => controller.abort();
  }, [tick]);

  useEffect(() => {
    const controller = new AbortController();
    const filter =
      state === "open"
        ? { open: true }
        : state === "overdue"
          ? { overdue: true }
          : state === "all"
            ? {}
            : { status: [state] };
    ops.workOrders
      .list(
        {
          ...filter,
          priority: priority ? [priority] : undefined,
          assignee_id: assignee ?? undefined,
          q,
          sort,
          order,
          limit: LIMIT,
          offset,
        },
        controller.signal,
      )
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
  }, [state, priority, assignee, q, sort, order, offset, tick]);

  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setOffset(0);
  };

  return (
    <div className="space-y-6">
      <section aria-label="Recommended maintenance" className="space-y-3">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold">
            <Sparkles className="size-4 text-accent" aria-hidden /> Recommended maintenance
          </h2>
          <p className="text-[11px] text-muted-foreground">
            From the latest wear, remaining-life and failure-risk predictions and known-fault anomaly
            episodes. The models were trained on simulated run-to-failure data and are not
            validated on real equipment, so treat due dates as planning guidance. Recommendations
            that already have an open work order are hidden.
          </p>
        </div>
        <ErrorNote error={recError} />
        {recs === null && !recError && <p className="text-xs text-muted-foreground">Loading…</p>}
        {recs?.length === 0 && (
          <p className="rounded-lg border border-border bg-card/70 p-3 text-xs text-muted-foreground">
            Nothing recommended right now: no machine has significant predicted wear, sustained
            failure risk or a known-fault anomaly without a work order.
          </p>
        )}
        <ul className="grid gap-3 lg:grid-cols-2">
          {recs?.map((r) => (
            <RecommendationCard key={r.key} rec={r} users={users} onCreated={refresh} />
          ))}
        </ul>
      </section>

      <section aria-label="Work orders" className="space-y-3">
        <h2 className="text-sm font-semibold">Work orders</h2>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Status">
            <Select value={state} onChange={(e) => reset(setState)(e.target.value)}>
              <option value="open">Open</option>
              <option value="overdue">Overdue</option>
              {WORK_ORDER_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {STATUS_LABEL[s]}
                </option>
              ))}
              <option value="all">All (history)</option>
            </Select>
          </Field>
          <Field label="Priority">
            <Select value={priority} onChange={(e) => reset(setPriority)(e.target.value)}>
              <option value="">All</option>
              {PRIORITIES.map((p) => (
                <option key={p} value={p}>
                  {PRIORITY_LABEL[p]}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Technician">
            <UserSelect users={users} value={assignee} onChange={reset(setAssignee)} placeholder="Anyone" />
          </Field>
          <Field label="Search" className="min-w-40 flex-1">
            <span className="relative">
              <Search className="pointer-events-none absolute left-2 top-2 size-4 text-muted-foreground" aria-hidden />
              <Input
                className="w-full pl-7"
                placeholder="Title, machine or WO-12"
                value={search}
                onChange={(e) => reset(setSearch)(e.target.value)}
                maxLength={100}
              />
            </span>
          </Field>
          <Field label="Sort">
            <span className="flex gap-1">
              <Select value={sort} onChange={(e) => reset(setSort)(e.target.value)}>
                <option value="due_at">Due date</option>
                <option value="priority">Priority</option>
                <option value="created_at">Created</option>
                <option value="number">Number</option>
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
          {can("work_orders.manage") && (
          <Button variant={creating ? "secondary" : "default"} onClick={() => setCreating((c) => !c)}>
            <Plus /> New work order
          </Button>
          )}
        </div>
        {creating && (
          <NewWorkOrder
            users={users}
            onDone={() => {
              setCreating(false);
              refresh();
            }}
          />
        )}
        <ErrorNote error={error} />
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full min-w-[820px] text-left text-xs">
            <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Work order</th>
                <th className="px-3 py-2 font-medium">Priority</th>
                <th className="px-3 py-2 font-medium">Status</th>
                <th className="px-3 py-2 font-medium">Technician</th>
                <th className="px-3 py-2 font-medium">Due</th>
                <th className="px-3 py-2 font-medium">Scheduled</th>
                <th className="px-3 py-2 font-medium">Completed</th>
              </tr>
            </thead>
            <tbody>
              {data?.items.map((w) => (
                <tr key={w.id} className="border-t border-border align-top hover:bg-secondary/30">
                  <td className="px-3 py-2">
                    <Link href={`/maintenance/${w.id}`} className="font-medium hover:underline">
                      <span className="font-mono text-accent">WO-{w.number}</span> {w.title}
                    </Link>
                    <p className="mt-0.5 text-[11px] text-muted-foreground">
                      <Link href={`/machines/${w.asset_id}#operations`} className="font-mono hover:text-foreground">
                        {w.machine_tag}
                      </Link>{" "}
                      · {w.source}
                    </p>
                  </td>
                  <td className="px-3 py-2">
                    <PriorityChip priority={w.priority} />
                  </td>
                  <td className="px-3 py-2">
                    <StatusChip status={w.status} />
                  </td>
                  <td className="px-3 py-2">
                    {w.assignee?.name ?? <span className="text-muted-foreground">Unassigned</span>}
                  </td>
                  <td className={cn("px-3 py-2", w.overdue ? "font-medium text-destructive" : "text-muted-foreground")}>
                    {formatDate(w.due_at)}
                    {w.overdue && " · overdue"}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">{formatDate(w.scheduled_for)}</td>
                  <td className="px-3 py-2 text-muted-foreground">{formatDate(w.completed_at)}</td>
                </tr>
              ))}
              {data?.items.length === 0 && (
                <tr>
                  <td colSpan={7} className="px-3 py-6 text-center text-muted-foreground">
                    No work orders match these filters.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {data && <Pager total={data.total} limit={LIMIT} offset={offset} onChange={setOffset} />}
      </section>
    </div>
  );
}
