"use client";

import { Check, KeyRound, Minus } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { RoleBadge } from "@/components/auth/access";
import {
  ErrorNote,
  Field,
  Input,
  useAction,
} from "@/components/operations/shared";
import { AuditPanel } from "@/components/settings/audit-panel";
import { OrganizationPanel } from "@/components/settings/sites-panel";
import { TeamPanel } from "@/components/settings/team-panel";
import { Button } from "@/components/ui/button";
import { authApi, PERMISSION_LABEL, type RolesInfo } from "@/lib/auth";
import { cn } from "@/lib/utils";

const TABS = [
  { id: "organization", label: "Organization & sites" },
  { id: "team", label: "Team" },
  { id: "roles", label: "Roles & permissions" },
  { id: "audit", label: "Audit log" },
  { id: "account", label: "My account" },
] as const;
type Tab = (typeof TABS)[number]["id"];

/** Who may do what, generated from GET /auth/roles (the API's own table). */
function RolesPanel() {
  const { me } = useAuth();
  const [info, setInfo] = useState<RolesInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    authApi.roles(controller.signal).then(setInfo, (e: unknown) => {
      if (!controller.signal.aborted)
        setError(e instanceof Error ? e.message : "Failed to load roles");
    });
    return () => controller.abort();
  }, []);
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        A role says what someone may do; their sites say where. Organization
        admins reach every site. Your role:{" "}
        {me && <RoleBadge role={me.user.role} />}
      </p>
      <ErrorNote error={error} />
      {info && (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full min-w-[720px] text-left text-xs">
            <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Permission</th>
                {info.roles.map((r) => (
                  <th
                    key={r.role}
                    className={cn(
                      "px-3 py-2 text-center font-medium",
                      me?.user.role === r.role && "text-foreground",
                    )}
                  >
                    {r.label}
                    {me?.user.role === r.role && (
                      <span className="block text-[10px] text-primary">
                        you
                      </span>
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {info.permissions.map((p) => (
                <tr key={p.permission} className="border-t border-border">
                  <td className="px-3 py-2">
                    {PERMISSION_LABEL[p.permission] ?? p.permission}
                    <span className="block font-mono text-[10px] text-muted-foreground">
                      {p.permission}
                      {p.organization_wide
                        ? " · organization-wide"
                        : " · on assigned sites"}
                    </span>
                  </td>
                  {info.roles.map((r) => {
                    const has = r.permissions.includes(p.permission);
                    return (
                      <td key={r.role} className="px-3 py-2 text-center">
                        {has ? (
                          <Check
                            className="mx-auto size-4 text-success"
                            aria-label="allowed"
                          />
                        ) : (
                          <Minus
                            className="mx-auto size-4 text-muted-foreground/50"
                            aria-label="not allowed"
                          />
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {me && !me.is_platform_org && (
        <p className="text-[11px] text-muted-foreground">
          Platform controls (simulator, model registry, prediction jobs) belong
          to the operator of this deployment and are not available to your
          organization.
        </p>
      )}
    </div>
  );
}

function AccountPanel() {
  const { me } = useAuth();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [done, setDone] = useState(false);
  const action = useAction();
  if (!me) return null;
  const mismatch = repeat.length > 0 && next !== repeat;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (mismatch) return;
    const ok = await action.run(async () => {
      await authApi.changePassword(current, next);
      return true;
    });
    if (ok) {
      setDone(true);
      setCurrent("");
      setNext("");
      setRepeat("");
    }
  };

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <section className="rounded-lg border border-border bg-card/60 p-4 text-xs">
        <h2 className="text-sm font-semibold">Signed in as</h2>
        <dl className="mt-3 grid grid-cols-[8rem_1fr] gap-y-1.5">
          <dt className="text-muted-foreground">Name</dt>
          <dd>{me.user.name}</dd>
          <dt className="text-muted-foreground">Email</dt>
          <dd>{me.user.email}</dd>
          <dt className="text-muted-foreground">Organization</dt>
          <dd>{me.organization.name}</dd>
          <dt className="text-muted-foreground">Role</dt>
          <dd>
            <RoleBadge role={me.user.role} />
          </dd>
          <dt className="text-muted-foreground">Sites</dt>
          <dd>
            {me.all_sites
              ? "All sites"
              : me.sites.map((s) => s.name).join(", ") || "None yet"}
          </dd>
        </dl>
        <h3 className="mt-4 text-xs font-semibold">You can</h3>
        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-muted-foreground">
          {me.permissions.map((p) => (
            <li key={p}>{PERMISSION_LABEL[p] ?? p}</li>
          ))}
        </ul>
      </section>
      <section className="rounded-lg border border-border bg-card/60 p-4">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold">
          <KeyRound className="size-4" aria-hidden /> Change password
        </h2>
        <p className="text-[11px] text-muted-foreground">
          Signs you out on every other device.
        </p>
        <form className="mt-3 space-y-3" onSubmit={submit}>
          <Field label="Current password">
            <Input
              type="password"
              autoComplete="current-password"
              value={current}
              onChange={(e) => setCurrent(e.target.value)}
              required
            />
          </Field>
          <Field label="New password (at least 12 characters)">
            <Input
              type="password"
              autoComplete="new-password"
              value={next}
              onChange={(e) => {
                setNext(e.target.value);
                setDone(false);
              }}
              required
            />
          </Field>
          <Field label="Repeat new password">
            <Input
              type="password"
              autoComplete="new-password"
              value={repeat}
              onChange={(e) => setRepeat(e.target.value)}
              aria-invalid={mismatch || undefined}
              required
            />
          </Field>
          {mismatch && (
            <p className="text-[11px] text-warning">
              The passwords do not match.
            </p>
          )}
          <ErrorNote error={action.error} />
          {done && (
            <p className="text-[11px] text-success">Password changed.</p>
          )}
          <Button
            type="submit"
            size="sm"
            disabled={action.busy || !current || !next || mismatch}
          >
            Change password
          </Button>
        </form>
      </section>
    </div>
  );
}

export function SettingsView() {
  const router = useRouter();
  const params = useSearchParams();
  const requested = params.get("tab");
  const tab: Tab = TABS.some((t) => t.id === requested)
    ? (requested as Tab)
    : "organization";

  return (
    <div className="space-y-5">
      <div
        role="tablist"
        aria-label="Settings"
        className="flex gap-1 overflow-x-auto border-b border-border"
      >
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={tab === t.id}
            className={cn(
              "-mb-px shrink-0 border-b-2 px-3 py-2 text-sm",
              tab === t.id
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
            onClick={() =>
              router.replace(`/settings?tab=${t.id}`, { scroll: false })
            }
          >
            {t.label}
          </button>
        ))}
      </div>
      <div role="tabpanel">
        {tab === "organization" && <OrganizationPanel />}
        {tab === "team" && <TeamPanel />}
        {tab === "roles" && <RolesPanel />}
        {tab === "audit" && <AuditPanel />}
        {tab === "account" && <AccountPanel />}
      </div>
    </div>
  );
}
