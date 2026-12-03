"use client";

import { UserPlus } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  ErrorNote,
  Field,
  Input,
  Pager,
  Select,
  useAction,
  useActingUser,
} from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import {
  formatDate,
  ops,
  ROLE_LABEL,
  ROLES,
  type AuditEntry,
  type Role,
  type User,
} from "@/lib/operations";

/** People who can be assigned work. Not accounts: there is no sign-in yet. */
export function TeamPanel({ onChanged }: { onChanged: () => void }) {
  const [users, setUsers] = useState<User[] | null>(null);
  const [actor, setActor] = useActingUser();
  const { busy, error, run } = useAction();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("operator");

  const load = useCallback(() => {
    ops.users.list({ limit: 100 }).then((p) => setUsers(p.items), () => setUsers([]));
  }, []);
  useEffect(load, [load]);

  const done = () => {
    load();
    onChanged();
  };

  return (
    <div className="space-y-4">
      <p className="rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-xs">
        There is no sign-in yet. &ldquo;Act as&rdquo; only labels your changes in the audit log and
        timelines and chooses whose notifications you see; it is not access control.
        Authentication is the next milestone.
      </p>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={async (e) => {
          e.preventDefault();
          const created = await run(() => ops.users.create({ name: name.trim(), email: email.trim(), role }));
          if (created) {
            setName("");
            setEmail("");
            if (!actor) setActor(created.id);
            done();
          }
        }}
      >
        <Field label="Name">
          <Input required minLength={2} maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Email">
          <Input required type="email" maxLength={254} value={email} onChange={(e) => setEmail(e.target.value)} />
        </Field>
        <Field label="Role">
          <Select value={role} onChange={(e) => setRole(e.target.value as Role)}>
            {ROLES.map((r) => (
              <option key={r} value={r}>
                {ROLE_LABEL[r]}
              </option>
            ))}
          </Select>
        </Field>
        <Button type="submit" disabled={busy}>
          <UserPlus /> Add person
        </Button>
      </form>
      <ErrorNote error={error} />

      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full min-w-[640px] text-left text-xs">
          <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">Name</th>
              <th className="px-3 py-2 font-medium">Email</th>
              <th className="px-3 py-2 font-medium">Role</th>
              <th className="px-3 py-2 font-medium">Status</th>
              <th className="px-3 py-2 font-medium" />
            </tr>
          </thead>
          <tbody>
            {users?.map((u) => (
              <tr key={u.id} className="border-t border-border">
                <td className="px-3 py-2 font-medium">
                  {u.name}
                  {u.id === actor && <span className="ml-2 text-[10px] text-accent">(you)</span>}
                </td>
                <td className="px-3 py-2 text-muted-foreground">{u.email}</td>
                <td className="px-3 py-2">
                  <Select
                    aria-label={`Role of ${u.name}`}
                    value={u.role}
                    disabled={busy}
                    onChange={async (e) => {
                      const next = e.target.value as Role;
                      if (await run(() => ops.users.update(u.id, { role: next }))) done();
                    }}
                  >
                    {ROLES.map((r) => (
                      <option key={r} value={r}>
                        {ROLE_LABEL[r]}
                      </option>
                    ))}
                  </Select>
                </td>
                <td className="px-3 py-2">{u.active ? "Active" : "Deactivated"}</td>
                <td className="space-x-2 px-3 py-2 text-right">
                  {u.active && u.id !== actor && (
                    <Button size="xs" variant="outline" onClick={() => setActor(u.id)}>
                      Act as
                    </Button>
                  )}
                  <Button
                    size="xs"
                    variant="ghost"
                    disabled={busy}
                    title={u.active ? "Deactivated people keep their history but can't be assigned" : undefined}
                    onClick={async () => {
                      if (u.active && u.id === actor) setActor(null);
                      if (await run(() => ops.users.update(u.id, { active: !u.active }))) done();
                    }}
                  >
                    {u.active ? "Deactivate" : "Reactivate"}
                  </Button>
                </td>
              </tr>
            ))}
            {users?.length === 0 && (
              <tr>
                <td colSpan={5} className="px-3 py-6 text-center text-muted-foreground">
                  No people yet. Add the operators, technicians, engineers and managers who
                  handle alerts and maintenance.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const AUDIT_LIMIT = 25;

function changeText(changes: Record<string, unknown>): string {
  return Object.entries(changes)
    .filter(([, v]) => v !== null && v !== undefined)
    .map(([k, v]) =>
      Array.isArray(v) && v.length === 2 ? `${k}: ${String(v[0] ?? "—")} → ${String(v[1] ?? "—")}` : `${k}: ${String(v)}`,
    )
    .join("; ");
}

export function AuditPanel({ refreshKey }: { refreshKey: number }) {
  const [entity, setEntity] = useState("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ items: AuditEntry[]; total: number } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    ops
      .audit({ entity_type: entity || undefined, limit: AUDIT_LIMIT, offset }, controller.signal)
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
  }, [entity, offset, refreshKey]);

  return (
    <div className="space-y-3">
      <Field label="Record type" className="w-48">
        <Select
          value={entity}
          onChange={(e) => {
            setEntity(e.target.value);
            setOffset(0);
          }}
        >
          <option value="">All</option>
          <option value="alert">Alerts</option>
          <option value="incident">Incidents</option>
          <option value="work_order">Work orders</option>
          <option value="user">People</option>
        </Select>
      </Field>
      <ErrorNote error={error} />
      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full min-w-[640px] text-left text-xs">
          <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">When</th>
              <th className="px-3 py-2 font-medium">Who</th>
              <th className="px-3 py-2 font-medium">Action</th>
              <th className="px-3 py-2 font-medium">Changes</th>
            </tr>
          </thead>
          <tbody>
            {data?.items.map((a) => (
              <tr key={a.id} className="border-t border-border align-top">
                <td className="whitespace-nowrap px-3 py-2 text-muted-foreground">{formatDate(a.at)}</td>
                <td className="px-3 py-2">{a.actor?.name ?? <span className="text-muted-foreground">System</span>}</td>
                <td className="px-3 py-2 font-mono">{a.action}</td>
                <td className="px-3 py-2 text-muted-foreground">{changeText(a.changes)}</td>
              </tr>
            ))}
            {data?.items.length === 0 && (
              <tr>
                <td colSpan={4} className="px-3 py-6 text-center text-muted-foreground">
                  Nothing recorded yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {data && <Pager total={data.total} limit={AUDIT_LIMIT} offset={offset} onChange={setOffset} />}
    </div>
  );
}
