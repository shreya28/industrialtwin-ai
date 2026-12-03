"use client";

import { Search } from "lucide-react";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { AccessDenied } from "@/components/auth/access";
import {
  ErrorNote,
  Field,
  Input,
  Pager,
  Select,
} from "@/components/operations/shared";
import { orgApi, type AuditRecord } from "@/lib/auth";
import { formatDate } from "@/lib/operations";

const LIMIT = 30;

/** Action prefixes the API accepts as filters (`action=user.` matches every user action). */
const ACTION_GROUPS = [
  { value: "", label: "All actions" },
  { value: "auth.", label: "Sign-ins" },
  { value: "user.", label: "People and roles" },
  { value: "organization.", label: "Organization" },
  { value: "site.", label: "Sites" },
  { value: "asset.", label: "Machines" },
  { value: "sensor.", label: "Sensors" },
  { value: "alert.", label: "Alerts" },
  { value: "incident.", label: "Incidents" },
  { value: "work_order.", label: "Maintenance" },
];

export function changeText(changes: Record<string, unknown>): string {
  return Object.entries(changes)
    .filter(([, v]) => v !== null && v !== undefined)
    .map(([k, v]) =>
      Array.isArray(v) && v.length === 2
        ? `${k}: ${String(v[0] ?? "—")} → ${String(v[1] ?? "—")}`
        : `${k}: ${Array.isArray(v) ? v.join(", ") : String(v)}`,
    )
    .join("; ");
}

/** Read-only audit trail: the API has no endpoint to change it and the database refuses
 * updates and deletes. */
export function AuditPanel() {
  const { me, can } = useAuth();
  const [q, setQ] = useState("");
  const [action, setAction] = useState("");
  const [site, setSite] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{
    items: AuditRecord[];
    total: number;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const allowed = can("audit.read");

  useEffect(() => {
    if (!allowed) return;
    const controller = new AbortController();
    const t = setTimeout(() => {
      orgApi
        .audit(
          {
            q: q.trim() || undefined,
            action: action || undefined,
            site_id: site || undefined,
            start: start ? new Date(start).toISOString() : undefined,
            end: end ? new Date(end).toISOString() : undefined,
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
            if (!controller.signal.aborted)
              setError(e instanceof Error ? e.message : "Failed to load");
          },
        );
    }, 200);
    return () => {
      clearTimeout(t);
      controller.abort();
    };
  }, [allowed, q, action, site, start, end, offset]);

  if (!allowed) return <AccessDenied permission="audit.read" />;
  const reset = () => setOffset(0);

  return (
    <div className="space-y-3">
      <p className="text-[11px] text-muted-foreground">
        {me?.all_sites
          ? "Every recorded change in the organization."
          : "Changes on your sites, plus organization-level entries."}{" "}
        Entries cannot be edited or deleted.
      </p>
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Search" className="w-56">
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-2 top-2 size-3.5 text-muted-foreground"
              aria-hidden
            />
            <Input
              className="w-full pl-7"
              placeholder="Action, person or change"
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                reset();
              }}
            />
          </div>
        </Field>
        <Field label="Action" className="w-44">
          <Select
            value={action}
            onChange={(e) => {
              setAction(e.target.value);
              reset();
            }}
          >
            {ACTION_GROUPS.map((g) => (
              <option key={g.value} value={g.value}>
                {g.label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Site" className="w-44">
          <Select
            value={site}
            onChange={(e) => {
              setSite(e.target.value);
              reset();
            }}
          >
            <option value="">All</option>
            {me?.sites.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} · {s.code}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="From">
          <Input
            type="datetime-local"
            value={start}
            onChange={(e) => {
              setStart(e.target.value);
              reset();
            }}
          />
        </Field>
        <Field label="To">
          <Input
            type="datetime-local"
            value={end}
            onChange={(e) => {
              setEnd(e.target.value);
              reset();
            }}
          />
        </Field>
      </div>
      <ErrorNote error={error} />
      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full min-w-[760px] text-left text-xs">
          <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">When</th>
              <th className="px-3 py-2 font-medium">Who</th>
              <th className="px-3 py-2 font-medium">Action</th>
              <th className="px-3 py-2 font-medium">Record</th>
              <th className="px-3 py-2 font-medium">Site</th>
              <th className="px-3 py-2 font-medium">Details</th>
            </tr>
          </thead>
          <tbody>
            {data?.items.map((a) => (
              <tr key={a.id} className="border-t border-border align-top">
                <td className="whitespace-nowrap px-3 py-2 text-muted-foreground">
                  {formatDate(a.at)}
                </td>
                <td className="px-3 py-2">
                  {a.actor?.name ?? (
                    <span className="text-muted-foreground">System</span>
                  )}
                </td>
                <td className="px-3 py-2 font-mono">{a.action}</td>
                <td className="px-3 py-2 text-muted-foreground">
                  {a.entity_type}{" "}
                  <span className="font-mono text-[10px]">
                    {a.entity_id.slice(0, 8)}
                  </span>
                </td>
                <td className="px-3 py-2 font-mono text-muted-foreground">
                  {a.site_code ?? "—"}
                </td>
                <td className="px-3 py-2 text-muted-foreground">
                  {changeText(a.changes)}
                </td>
              </tr>
            ))}
            {data?.items.length === 0 && (
              <tr>
                <td
                  colSpan={6}
                  className="px-3 py-6 text-center text-muted-foreground"
                >
                  Nothing recorded for these filters.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {data && (
        <Pager
          total={data.total}
          limit={LIMIT}
          offset={offset}
          onChange={setOffset}
        />
      )}
    </div>
  );
}
