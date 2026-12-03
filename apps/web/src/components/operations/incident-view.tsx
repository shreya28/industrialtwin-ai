"use client";

import { ArrowLeft, ExternalLink, Wrench } from "lucide-react";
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
  SeverityBadge,
  SimulatedChip,
  StatusChip,
  TextArea,
  useAction,
  UserSelect,
  useUsers,
} from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { useLiveStream, type LiveEvent } from "@/lib/live";
import {
  ACTION_LABEL,
  formatDate,
  formatDuration,
  INCIDENT_NEXT,
  ops,
  PRIORITIES,
  PRIORITY_LABEL,
  RULE_LABEL,
  SEVERITIES,
  SEVERITY_META,
  fromLocalInput,
  type IncidentDetail,
  type IncidentStatus,
  type Priority,
  type Severity,
} from "@/lib/operations";
import { AskCopilot } from "@/components/copilot/ask-copilot";

const card = "rounded-lg border border-border bg-card/70 p-4";

function StatusActions({ incident, onChanged }: { incident: IncidentDetail; onChanged: (i: IncidentDetail) => void }) {
  const { busy, error, run } = useAction();
  const [target, setTarget] = useState<IncidentStatus | null>(null);
  const [note, setNote] = useState("");
  const [rootCause, setRootCause] = useState(incident.root_cause ?? "");
  const [resolution, setResolution] = useState(incident.resolution ?? "");
  const next = INCIDENT_NEXT[incident.status];
  if (next.length === 0) {
    return <p className="text-xs text-muted-foreground">Closed incidents are read-only.</p>;
  }
  const resolving = target === "resolved";
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {next.map((s) => (
          <Button
            key={s}
            size="sm"
            variant={target === s ? "default" : "outline"}
            onClick={() => setTarget(target === s ? null : s)}
          >
            {incident.status === "resolved" && s === "investigating" ? "Reopen" : ACTION_LABEL[s]}
          </Button>
        ))}
      </div>
      {target && (
        <form
          className="space-y-2 rounded-md border border-border p-3"
          onSubmit={async (e) => {
            e.preventDefault();
            const updated = await run(() =>
              ops.incidents.status(incident.id, {
                status: target,
                note: note.trim() || null,
                root_cause: resolving ? rootCause.trim() || null : null,
                resolution: resolving ? resolution.trim() || null : null,
              }),
            );
            if (updated) {
              setTarget(null);
              setNote("");
              onChanged(updated);
            }
          }}
        >
          {resolving && (
            <>
              <Field label="Root cause (optional)">
                <TextArea maxLength={5000} value={rootCause} onChange={(e) => setRootCause(e.target.value)} />
              </Field>
              <Field label="Resolution (required): what was done">
                <TextArea required maxLength={5000} value={resolution} onChange={(e) => setResolution(e.target.value)} />
              </Field>
            </>
          )}
          {!resolving && (
            <Field label="Note (optional)">
              <Input maxLength={5000} value={note} onChange={(e) => setNote(e.target.value)} />
            </Field>
          )}
          <Button size="sm" type="submit" disabled={busy || (resolving && !resolution.trim())}>
            Confirm: {incident.status === "resolved" && target === "investigating" ? "Reopen" : ACTION_LABEL[target]}
          </Button>
        </form>
      )}
      <ErrorNote error={error} />
    </div>
  );
}

function CreateWorkOrder({ incident, onCreated }: { incident: IncidentDetail; onCreated: () => void }) {
  const { users } = useUsers();
  const { busy, error, run } = useAction();
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState(incident.title);
  const [action, setAction] = useState(incident.alerts[0]?.recommended_action ?? "");
  const [priority, setPriority] = useState<Priority>(incident.severity === "critical" ? "urgent" : "high");
  const [due, setDue] = useState("");
  const [assignee, setAssignee] = useState<string | null>(null);
  if (!open) {
    return (
      <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
        <Wrench /> Create work order
      </Button>
    );
  }
  return (
    <form
      className="grid gap-2 rounded-md border border-border p-3 sm:grid-cols-2"
      onSubmit={async (e) => {
        e.preventDefault();
        const created = await run(() =>
          ops.workOrders.create({
            asset_id: incident.asset_id,
            incident_id: incident.id,
            title: title.trim(),
            issue: incident.description || incident.title,
            recommended_action: action.trim(),
            priority,
            due_at: fromLocalInput(due),
            assignee_id: assignee,
          }),
        );
        if (created) {
          setOpen(false);
          onCreated();
        }
      }}
    >
      <Field label="Title" className="sm:col-span-2">
        <Input required minLength={3} maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} />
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
      <div className="flex items-end gap-2">
        <Button size="sm" type="submit" disabled={busy || !action.trim()}>
          Create
        </Button>
        <Button size="sm" type="button" variant="ghost" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
      <div className="sm:col-span-2">
        <ErrorNote error={error} />
      </div>
    </form>
  );
}

export function IncidentView() {
  const { can } = useAuth();
  const { id } = useParams<{ id: string }>();
  const [incident, setIncident] = useState<IncidentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { users } = useUsers();
  const assign = useAction();
  const edit = useAction();
  const [severity, setSeverity] = useState<Severity | "">("");

  const load = useCallback(
    (signal?: AbortSignal) =>
      ops.incidents.get(id, signal).then(
        (i) => {
          setIncident(i);
          setError(null);
        },
        (e: unknown) => {
          if (!signal?.aborted) setError(e instanceof Error ? e.message : "Failed to load incident");
        },
      ),
    [id],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  // Linked alerts change state on their own (auto-resolve): refresh on engine events.
  useLiveStream(useCallback((e: LiveEvent) => e.type === "alerts" && void load(), [load]));

  if (error && !incident) {
    return (
      <div className="space-y-3">
        <ErrorNote error={error} />
        <Link href="/operations?tab=incidents" className="text-sm text-accent hover:underline">
          Back to incidents
        </Link>
      </div>
    );
  }
  if (!incident) return <p className="text-sm text-muted-foreground">Loading incident…</p>;
  const closed = incident.status === "closed";

  return (
    <div className="space-y-5">
      <Link href="/operations?tab=incidents" className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-3.5" aria-hidden /> Incidents
      </Link>
      <header className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-sm text-accent">INC-{incident.number}</span>
          <SeverityBadge severity={incident.severity} />
          <StatusChip status={incident.status} />
          <span className="ml-auto">
            <AskCopilot
              context={{ incident_id: incident.id, machine_id: incident.asset_id, page: "incident" }}
              question={`Summarise INC-${incident.number}: its evidence, linked alerts and work orders, and what to check next.`}
            />
          </span>
        </div>
        <h2 className="text-lg font-semibold tracking-tight">{incident.title}</h2>
        <p className="text-xs text-muted-foreground">
          <Link href={`/machines/${incident.asset_id}#operations`} className="font-mono hover:text-foreground">
            {incident.machine_tag}
          </Link>{" "}
          {incident.machine_name} · opened {formatDate(incident.opened_at)}
          {incident.created_by ? ` by ${incident.created_by.name}` : ""}
        </p>
      </header>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <section className={card} aria-label="Details">
            <h3 className="mb-2 text-sm font-semibold">Details</h3>
            <p className="whitespace-pre-line text-xs">{incident.description || "No description."}</p>
            {(incident.root_cause || incident.resolution) && (
              <dl className="mt-3 grid gap-2 border-t border-border pt-3 text-xs sm:grid-cols-2">
                <div>
                  <dt className="text-[11px] text-muted-foreground">Root cause</dt>
                  <dd className="whitespace-pre-line">{incident.root_cause ?? "—"}</dd>
                </div>
                <div>
                  <dt className="text-[11px] text-muted-foreground">Resolution</dt>
                  <dd className="whitespace-pre-line">{incident.resolution ?? "—"}</dd>
                </div>
              </dl>
            )}
          </section>

          <section className={card} aria-label="Linked alerts">
            <h3 className="mb-2 text-sm font-semibold">Linked alerts ({incident.alerts.length})</h3>
            {incident.alerts.length === 0 && (
              <p className="text-xs text-muted-foreground">
                None. Link alerts from Operations → Alerts (&ldquo;Link to open incident&rdquo;).
              </p>
            )}
            <ul className="space-y-2">
              {incident.alerts.map((a) => (
                <li key={a.id} className="rounded-md border border-border p-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <SeverityBadge severity={a.severity} />
                    <StatusChip status={a.status} />
                    <span className="font-medium">{a.title}</span>
                    <SimulatedChip simulated={a.simulated} />
                  </div>
                  <p className="mt-1 text-muted-foreground">
                    {RULE_LABEL[a.rule]} · first seen {formatDate(a.first_seen_at)} · {formatDuration(a.duration_s)}
                    {a.source_link && (
                      <>
                        {" · "}
                        <Link href={a.source_link} className="inline-flex items-center gap-1 text-accent hover:underline">
                          origin <ExternalLink className="size-3" aria-hidden />
                        </Link>
                      </>
                    )}
                  </p>
                </li>
              ))}
            </ul>
          </section>

          <section className={card} aria-label="Timeline">
            <h3 className="mb-3 text-sm font-semibold">Investigation timeline</h3>
            <EventTimeline
              events={incident.events}
              canNote={!closed && can("notes.add")}
              onNote={async (note) => {
                const updated = await ops.incidents.note(incident.id, note);
                setIncident(updated);
                return updated;
              }}
            />
          </section>
        </div>

        <aside className="space-y-4">
          <section className={card} aria-label="Status">
            <h3 className="mb-2 text-sm font-semibold">Status</h3>
            {can("incidents.manage") ? (
              <StatusActions incident={incident} onChanged={setIncident} />
            ) : (
              <p className="text-[11px] text-muted-foreground">Your role can view this incident but not change it.</p>
            )}
          </section>

          <section className={card} aria-label="Assignment">
            <h3 className="mb-2 text-sm font-semibold">Assignee</h3>
            <UserSelect
              users={users}
              value={incident.assignee?.id ?? null}
              disabled={closed || assign.busy || !can("incidents.manage")}
              className="w-full"
              aria-label="Assignee"
              onChange={async (uid) => {
                const updated = await assign.run(() => ops.incidents.assign(incident.id, uid));
                if (updated) setIncident(updated);
              }}
            />
            {incident.assignee && !users.some((u) => u.id === incident.assignee?.id) && (
              <p className="mt-1 text-[11px] text-muted-foreground">{incident.assignee.name} (deactivated)</p>
            )}
            <ErrorNote error={assign.error} />
            <div className="mt-3 border-t border-border pt-3">
              <Field label="Severity">
                <Select
                  value={severity || incident.severity}
                  disabled={closed || edit.busy || !can("incidents.manage")}
                  onChange={async (e) => {
                    const next = e.target.value as Severity;
                    setSeverity(next);
                    const updated = await edit.run(() => ops.incidents.update(incident.id, { severity: next }));
                    if (updated) setIncident(updated);
                    setSeverity("");
                  }}
                >
                  {SEVERITIES.map((s) => (
                    <option key={s} value={s}>
                      {SEVERITY_META[s].label}
                    </option>
                  ))}
                </Select>
              </Field>
              <ErrorNote error={edit.error} />
            </div>
          </section>

          <section className={card} aria-label="Durations">
            <h3 className="mb-2 text-sm font-semibold">Response times</h3>
            <dl className="grid grid-cols-2 gap-2 text-xs">
              <dt className="text-muted-foreground">To acknowledge</dt>
              <dd className="font-mono">{formatDuration(incident.time_to_acknowledge_s)}</dd>
              <dt className="text-muted-foreground">To resolve</dt>
              <dd className="font-mono">{formatDuration(incident.time_to_resolve_s)}</dd>
              <dt className="text-muted-foreground">{incident.resolved_at ? "Was open" : "Open for"}</dt>
              <dd className="font-mono">{formatDuration(incident.open_duration_s)}</dd>
              {incident.closed_at && (
                <>
                  <dt className="text-muted-foreground">Closed</dt>
                  <dd>{formatDate(incident.closed_at)}</dd>
                </>
              )}
            </dl>
          </section>

          <section className={card} aria-label="Work orders">
            <h3 className="mb-2 text-sm font-semibold">Work orders</h3>
            <ul className="mb-3 space-y-1.5">
              {incident.work_orders.map((w) => (
                <li key={w.id} className="flex flex-wrap items-center gap-2 text-xs">
                  <Link href={`/maintenance/${w.id}`} className="font-mono text-accent hover:underline">
                    WO-{w.number}
                  </Link>
                  <span className="flex-1">{w.title}</span>
                  <PriorityChip priority={w.priority} />
                  <StatusChip status={w.status} />
                </li>
              ))}
              {incident.work_orders.length === 0 && <li className="text-xs text-muted-foreground">None yet.</li>}
            </ul>
            {!closed && can("work_orders.manage") && (
              <CreateWorkOrder incident={incident} onCreated={() => void load()} />
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
