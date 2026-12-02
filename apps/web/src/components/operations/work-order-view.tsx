"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { EventTimeline } from "@/components/operations/event-timeline";
import {
  ErrorNote,
  Field,
  Input,
  PriorityChip,
  Select,
  StatusChip,
  TextArea,
  useAction,
  UserSelect,
  useUsers,
} from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import {
  ACTION_LABEL,
  formatDate,
  fromLocalInput,
  ops,
  PRIORITIES,
  PRIORITY_LABEL,
  toLocalInput,
  WORK_ORDER_NEXT,
  type Priority,
  type WorkOrderDetail,
  type WorkOrderStatus,
} from "@/lib/operations";

const card = "rounded-lg border border-border bg-card/70 p-4";

function StatusActions({ wo, onChanged }: { wo: WorkOrderDetail; onChanged: (w: WorkOrderDetail) => void }) {
  const { busy, error, run } = useAction();
  const [target, setTarget] = useState<WorkOrderStatus | null>(null);
  const [when, setWhen] = useState(toLocalInput(wo.scheduled_for ?? wo.due_at));
  const [notes, setNotes] = useState("");
  const [note, setNote] = useState("");
  const next = WORK_ORDER_NEXT[wo.status];
  if (next.length === 0) {
    return <p className="text-xs text-muted-foreground">This work order is {wo.status} and read-only.</p>;
  }
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {next.map((s) => (
          <Button
            key={s}
            size="sm"
            variant={target === s ? "default" : s === "cancelled" ? "ghost" : "outline"}
            onClick={() => setTarget(target === s ? null : s)}
          >
            {ACTION_LABEL[s]}
          </Button>
        ))}
      </div>
      {target && (
        <form
          className="space-y-2 rounded-md border border-border p-3"
          onSubmit={async (e) => {
            e.preventDefault();
            const updated = await run(() =>
              ops.workOrders.status(wo.id, {
                status: target,
                note: note.trim() || null,
                scheduled_for: target === "scheduled" ? fromLocalInput(when) : null,
                completion_notes: target === "completed" ? notes.trim() : null,
              }),
            );
            if (updated) {
              setTarget(null);
              setNote("");
              onChanged(updated);
            }
          }}
        >
          {target === "scheduled" && (
            <Field label="Scheduled for (required)">
              <Input required type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />
            </Field>
          )}
          {target === "completed" ? (
            <Field label="Completion notes (required): what was done, parts used, readings">
              <TextArea required maxLength={5000} value={notes} onChange={(e) => setNotes(e.target.value)} />
            </Field>
          ) : (
            <Field label="Note (optional)">
              <Input maxLength={5000} value={note} onChange={(e) => setNote(e.target.value)} />
            </Field>
          )}
          <Button
            size="sm"
            type="submit"
            disabled={busy || (target === "completed" && !notes.trim()) || (target === "scheduled" && !when)}
          >
            Confirm: {ACTION_LABEL[target]}
          </Button>
        </form>
      )}
      <ErrorNote error={error} />
    </div>
  );
}

function EditDetails({ wo, onChanged }: { wo: WorkOrderDetail; onChanged: (w: WorkOrderDetail) => void }) {
  const { busy, error, run } = useAction();
  const [priority, setPriority] = useState<Priority>(wo.priority);
  const [due, setDue] = useState(toLocalInput(wo.due_at));
  const dirty = priority !== wo.priority || due !== toLocalInput(wo.due_at);
  return (
    <form
      className="space-y-2"
      onSubmit={async (e) => {
        e.preventDefault();
        const updated = await run(() => ops.workOrders.update(wo.id, { priority, due_at: fromLocalInput(due) }));
        if (updated) onChanged(updated);
      }}
    >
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
      <Button size="sm" variant="outline" type="submit" disabled={busy || !dirty}>
        Save
      </Button>
      <ErrorNote error={error} />
    </form>
  );
}

export function WorkOrderView() {
  const { can } = useAuth();
  const { id } = useParams<{ id: string }>();
  const [wo, setWo] = useState<WorkOrderDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { users } = useUsers();
  const assign = useAction();

  const load = useCallback(
    (signal?: AbortSignal) =>
      ops.workOrders.get(id, signal).then(
        (w) => {
          setWo(w);
          setError(null);
        },
        (e: unknown) => {
          if (!signal?.aborted) setError(e instanceof Error ? e.message : "Failed to load work order");
        },
      ),
    [id],
  );
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  if (error && !wo) {
    return (
      <div className="space-y-3">
        <ErrorNote error={error} />
        <Link href="/maintenance" className="text-sm text-accent hover:underline">
          Back to maintenance
        </Link>
      </div>
    );
  }
  if (!wo) return <p className="text-sm text-muted-foreground">Loading work order…</p>;
  const open = WORK_ORDER_NEXT[wo.status].length > 0;

  return (
    <div className="space-y-5">
      <Link href="/maintenance" className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-3.5" aria-hidden /> Maintenance
      </Link>
      <header className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-sm text-accent">WO-{wo.number}</span>
          <PriorityChip priority={wo.priority} />
          <StatusChip status={wo.status} />
          {wo.overdue && <span className="text-xs font-medium text-destructive">Overdue</span>}
        </div>
        <h2 className="text-lg font-semibold tracking-tight">{wo.title}</h2>
        <p className="text-xs text-muted-foreground">
          <Link href={`/machines/${wo.asset_id}#operations`} className="font-mono hover:text-foreground">
            {wo.machine_tag}
          </Link>{" "}
          {wo.machine_name} · created {formatDate(wo.created_at)}
          {wo.created_by ? ` by ${wo.created_by.name}` : ""} · source: {wo.source}
          {wo.incident && (
            <>
              {" · "}
              <Link href={`/incidents/${wo.incident.id}`} className="text-accent hover:underline">
                INC-{wo.incident.number}
              </Link>
            </>
          )}
        </p>
      </header>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <section className={card} aria-label="Issue">
            <h3 className="mb-1 text-sm font-semibold">Issue</h3>
            <p className="whitespace-pre-line text-xs">{wo.issue}</p>
            <h3 className="mb-1 mt-3 text-sm font-semibold">Recommended maintenance</h3>
            <p className="whitespace-pre-line text-xs">{wo.recommended_action}</p>
            {wo.completion_notes && (
              <>
                <h3 className="mb-1 mt-3 text-sm font-semibold">Completion notes</h3>
                <p className="whitespace-pre-line text-xs">{wo.completion_notes}</p>
              </>
            )}
            {Object.keys(wo.evidence).length > 0 && (
              <details className="mt-3 text-xs">
                <summary className="cursor-pointer text-muted-foreground">Model evidence</summary>
                <pre className="mt-2 overflow-x-auto rounded-md bg-background/60 p-2 font-mono text-[11px]">
                  {JSON.stringify(wo.evidence, null, 2)}
                </pre>
              </details>
            )}
          </section>
          <section className={card} aria-label="History">
            <h3 className="mb-3 text-sm font-semibold">History</h3>
            <EventTimeline
              events={wo.events}
              canNote={can("notes.add")}
              onNote={async (note) => {
                const updated = await ops.workOrders.note(wo.id, note);
                setWo(updated);
                return updated;
              }}
            />
          </section>
        </div>
        <aside className="space-y-4">
          <section className={card} aria-label="Status">
            <h3 className="mb-2 text-sm font-semibold">Status</h3>
            {can("work_orders.manage") ? (
              <StatusActions wo={wo} onChanged={setWo} />
            ) : (
              <p className="text-[11px] text-muted-foreground">Your role can view this work order but not change it.</p>
            )}
          </section>
          <section className={card} aria-label="Technician">
            <h3 className="mb-2 text-sm font-semibold">Technician</h3>
            <UserSelect
              users={users}
              value={wo.assignee?.id ?? null}
              disabled={!open || assign.busy || !can("work_orders.manage")}
              className="w-full"
              aria-label="Technician"
              onChange={async (uid) => {
                const updated = await assign.run(() => ops.workOrders.assign(wo.id, uid));
                if (updated) setWo(updated);
              }}
            />
            <ErrorNote error={assign.error} />
          </section>
          <section className={card} aria-label="Schedule">
            <h3 className="mb-2 text-sm font-semibold">Schedule</h3>
            <dl className="mb-3 grid grid-cols-2 gap-1 text-xs">
              <dt className="text-muted-foreground">Due</dt>
              <dd>{formatDate(wo.due_at)}</dd>
              <dt className="text-muted-foreground">Scheduled for</dt>
              <dd>{formatDate(wo.scheduled_for)}</dd>
              <dt className="text-muted-foreground">Started</dt>
              <dd>{formatDate(wo.started_at)}</dd>
              <dt className="text-muted-foreground">Completed</dt>
              <dd>{formatDate(wo.completed_at)}</dd>
            </dl>
            {open && can("work_orders.manage") && <EditDetails key={wo.updated_at} wo={wo} onChanged={setWo} />}
          </section>
        </aside>
      </div>
    </div>
  );
}
