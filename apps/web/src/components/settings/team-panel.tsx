"use client";

import {
  Check,
  Copy,
  MailPlus,
  Pencil,
  RotateCcw,
  Save,
  Search,
  UserCheck,
  UserX,
  X,
} from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { RoleBadge } from "@/components/auth/access";
import {
  ErrorNote,
  Field,
  Input,
  Pager,
  Select,
  useAction,
} from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import {
  grantableRoles,
  orgApi,
  ROLE_LABEL,
  type InviteResult,
  type Me,
  type Member,
  type MemberStatus,
  type Role,
} from "@/lib/auth";
import { formatDate } from "@/lib/operations";
import { cn } from "@/lib/utils";

const LIMIT = 25;

const STATUS_STYLE: Record<MemberStatus, string> = {
  active: "text-success",
  invited: "text-warning",
  deactivated: "text-muted-foreground",
};

/** Sites a manager can hand out: their own non-archived sites. */
function grantableSites(me: Me) {
  return me.sites.filter((s) => !s.archived);
}

function SitePicker({
  me,
  value,
  onChange,
  disabled,
}: {
  me: Me;
  value: string[];
  onChange: (ids: string[]) => void;
  disabled?: boolean;
}) {
  const sites = grantableSites(me);
  if (sites.length === 0)
    return (
      <p className="text-[11px] text-muted-foreground">
        No active sites to grant.
      </p>
    );
  return (
    <fieldset className="flex flex-wrap gap-x-3 gap-y-1" disabled={disabled}>
      <legend className="sr-only">Sites</legend>
      {sites.map((s) => (
        <label key={s.id} className="flex items-center gap-1.5 text-xs">
          <input
            type="checkbox"
            checked={value.includes(s.id)}
            onChange={(e) =>
              onChange(
                e.target.checked
                  ? [...value, s.id]
                  : value.filter((id) => id !== s.id),
              )
            }
          />
          {s.name}{" "}
          <span className="font-mono text-[10px] text-muted-foreground">
            {s.code}
          </span>
        </label>
      ))}
    </fieldset>
  );
}

/** The one-time invitation link. No email is sent: the inviter shares it. */
function InviteLink({
  result,
  onClose,
}: {
  result: InviteResult;
  onClose: () => void;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <div
      role="status"
      className="space-y-2 rounded-md border border-primary/40 bg-primary/5 p-3"
    >
      <p className="text-xs">
        Invitation for <span className="font-medium">{result.user.name}</span> (
        {result.user.email}). Share this link with them yourself; it works once
        and expires {formatDate(result.expires_at)}. It will not be shown again.
      </p>
      <div className="flex gap-2">
        <Input
          readOnly
          value={result.invitation_url}
          className="flex-1 font-mono text-xs"
          onFocus={(e) => e.target.select()}
        />
        <Button
          size="sm"
          variant="outline"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(result.invitation_url);
              setCopied(true);
            } catch {
              setCopied(false);
            }
          }}
        >
          {copied ? <Check /> : <Copy />} {copied ? "Copied" : "Copy"}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={onClose}
          aria-label="Dismiss"
        >
          <X />
        </Button>
      </div>
    </div>
  );
}

function InviteForm({
  me,
  onInvited,
}: {
  me: Me;
  onInvited: (r: InviteResult) => void;
}) {
  const roles = grantableRoles(me);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>(
    roles.includes("operator") ? "operator" : roles[0],
  );
  const [siteIds, setSiteIds] = useState<string[]>(() => {
    const sites = grantableSites(me);
    return sites.length === 1 ? [sites[0].id] : [];
  });
  const action = useAction();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const out = await action.run(() =>
      orgApi.members.invite({
        name: name.trim(),
        email: email.trim(),
        role,
        site_ids: role === "org_admin" ? [] : siteIds,
      }),
    );
    if (out) {
      setName("");
      setEmail("");
      onInvited(out);
    }
  };

  return (
    <form
      onSubmit={submit}
      className="space-y-3 rounded-md border border-border bg-background/40 p-3"
    >
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Name" className="w-48">
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
          />
        </Field>
        <Field label="Email" className="w-56">
          <Input
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
        </Field>
        <Field label="Role" className="w-48">
          <Select
            value={role}
            onChange={(e) => setRole(e.target.value as Role)}
          >
            {roles.map((r) => (
              <option key={r} value={r}>
                {ROLE_LABEL[r]}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {role === "org_admin" ? (
        <p className="text-[11px] text-muted-foreground">
          Organization admins reach every site.
        </p>
      ) : (
        <div className="space-y-1">
          <p className="text-[11px] text-muted-foreground">Sites</p>
          <SitePicker me={me} value={siteIds} onChange={setSiteIds} />
        </div>
      )}
      <ErrorNote error={action.error} />
      <Button
        type="submit"
        size="sm"
        disabled={
          action.busy ||
          !name.trim() ||
          !email.trim() ||
          (role !== "org_admin" && siteIds.length === 0)
        }
      >
        <MailPlus /> Create invitation link
      </Button>
    </form>
  );
}

function MemberEditor({
  me,
  member,
  onDone,
}: {
  me: Me;
  member: Member;
  onDone: () => void;
}) {
  const roles = grantableRoles(me);
  const [role, setRole] = useState<Role>(member.role);
  const [siteIds, setSiteIds] = useState<string[]>(member.site_ids);
  const action = useAction();
  const save = async () => {
    const body: { role?: Role; site_ids?: string[] } = {};
    if (role !== member.role) body.role = role;
    if (role !== "org_admin") body.site_ids = siteIds;
    if (await action.run(() => orgApi.members.update(member.id, body)))
      onDone();
  };
  return (
    <div className="space-y-2 rounded-md border border-border bg-background/40 p-3">
      <Field label="Role" className="w-56">
        <Select value={role} onChange={(e) => setRole(e.target.value as Role)}>
          {(roles.includes(member.role) ? roles : [member.role, ...roles]).map(
            (r) => (
              <option key={r} value={r}>
                {ROLE_LABEL[r]}
              </option>
            ),
          )}
        </Select>
      </Field>
      {role !== "org_admin" && (
        <div className="space-y-1">
          <p className="text-[11px] text-muted-foreground">Sites</p>
          <SitePicker me={me} value={siteIds} onChange={setSiteIds} />
        </div>
      )}
      <ErrorNote error={action.error} />
      <div className="flex gap-2">
        <Button size="sm" onClick={() => void save()} disabled={action.busy}>
          <Save /> Save
        </Button>
        <Button size="sm" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

export function TeamPanel() {
  const { me, can } = useAuth();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<"" | MemberStatus>("");
  const [role, setRole] = useState<"" | Role>("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ items: Member[]; total: number } | null>(
    null,
  );
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [inviting, setInviting] = useState(false);
  const [lastInvite, setLastInvite] = useState<InviteResult | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const action = useAction();
  const canInvite = can("users.manage_all") || can("users.invite");

  useEffect(() => {
    const controller = new AbortController();
    const t = setTimeout(() => {
      orgApi.members
        .list(
          {
            q: q.trim() || undefined,
            status: status || undefined,
            role: role || undefined,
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
              setError(
                e instanceof Error ? e.message : "Failed to load people",
              );
          },
        );
    }, 200);
    return () => {
      clearTimeout(t);
      controller.abort();
    };
  }, [q, status, role, offset, tick]);

  if (!me) return null;
  const reload = () => setTick((t) => t + 1);
  const siteName = (id: string) =>
    me.sites.find((s) => s.id === id)?.code ?? "other";

  return (
    <div className="space-y-4">
      <section className="rounded-lg border border-border bg-card/60 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold">Team</h2>
            <p className="text-[11px] text-muted-foreground">
              {can("users.manage_all")
                ? "You manage everyone in the organization."
                : canInvite
                  ? "You can invite and manage maintenance engineers, operators and viewers on your sites."
                  : "People who share a site with you. Only managers and admins change access."}
            </p>
          </div>
          {canInvite && !inviting && (
            <Button size="sm" onClick={() => setInviting(true)}>
              <MailPlus /> Invite someone
            </Button>
          )}
        </div>
        <div className="mt-3 space-y-3">
          {lastInvite && (
            <InviteLink
              result={lastInvite}
              onClose={() => setLastInvite(null)}
            />
          )}
          {inviting && (
            <>
              <InviteForm
                me={me}
                onInvited={(r) => {
                  setLastInvite(r);
                  setInviting(false);
                  reload();
                }}
              />
              <Button
                size="xs"
                variant="ghost"
                onClick={() => setInviting(false)}
              >
                Close
              </Button>
            </>
          )}
        </div>
      </section>

      <section className="space-y-3">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Search" className="w-56">
            <div className="relative">
              <Search
                className="pointer-events-none absolute left-2 top-2 size-3.5 text-muted-foreground"
                aria-hidden
              />
              <Input
                className="w-full pl-7"
                placeholder="Name or email"
                value={q}
                onChange={(e) => {
                  setQ(e.target.value);
                  setOffset(0);
                }}
              />
            </div>
          </Field>
          <Field label="Status" className="w-36">
            <Select
              value={status}
              onChange={(e) => {
                setStatus(e.target.value as "" | MemberStatus);
                setOffset(0);
              }}
            >
              <option value="">Any</option>
              <option value="active">Active</option>
              <option value="invited">Invited</option>
              <option value="deactivated">Deactivated</option>
            </Select>
          </Field>
          <Field label="Role" className="w-48">
            <Select
              value={role}
              onChange={(e) => {
                setRole(e.target.value as "" | Role);
                setOffset(0);
              }}
            >
              <option value="">Any</option>
              {Object.entries(ROLE_LABEL).map(([r, label]) => (
                <option key={r} value={r}>
                  {label}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <ErrorNote error={error ?? action.error} />
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full min-w-[760px] text-left text-xs">
            <thead className="bg-secondary/40 text-[11px] text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Person</th>
                <th className="px-3 py-2 font-medium">Role</th>
                <th className="px-3 py-2 font-medium">Sites</th>
                <th className="px-3 py-2 font-medium">Status</th>
                <th className="px-3 py-2 font-medium">Last sign-in</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {data?.items.map((m) => (
                <tr key={m.id} className="border-t border-border align-top">
                  <td className="px-3 py-2">
                    <p className="font-medium">
                      {m.name}
                      {m.id === me.user.id && (
                        <span className="ml-1 text-[10px] text-muted-foreground">
                          (you)
                        </span>
                      )}
                    </p>
                    <p className="text-[11px] text-muted-foreground">
                      {m.email}
                    </p>
                  </td>
                  <td className="px-3 py-2">
                    <RoleBadge role={m.role} />
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {m.all_sites
                      ? "All sites"
                      : m.site_ids.length
                        ? m.site_ids.map(siteName).join(", ")
                        : "None"}
                  </td>
                  <td
                    className={cn(
                      "px-3 py-2 capitalize",
                      STATUS_STYLE[m.status],
                    )}
                  >
                    {m.status}
                    {m.status === "invited" && m.invitation_expires_at && (
                      <span className="block text-[10px] normal-case text-muted-foreground">
                        link expires {formatDate(m.invitation_expires_at)}
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {formatDate(m.last_login_at)}
                  </td>
                  <td className="px-3 py-2">
                    {m.can_manage && editing !== m.id && (
                      <div className="flex flex-wrap justify-end gap-1">
                        {m.status !== "deactivated" && (
                          <Button
                            size="xs"
                            variant="ghost"
                            onClick={() => setEditing(m.id)}
                          >
                            <Pencil /> Role & sites
                          </Button>
                        )}
                        {m.status === "invited" && (
                          <Button
                            size="xs"
                            variant="outline"
                            disabled={action.busy}
                            onClick={async () => {
                              const r = await action.run(() =>
                                orgApi.members.reissue(m.id),
                              );
                              if (r) {
                                setLastInvite(r);
                                reload();
                              }
                            }}
                          >
                            <RotateCcw /> New link
                          </Button>
                        )}
                        {m.status === "deactivated" ? (
                          <Button
                            size="xs"
                            variant="outline"
                            disabled={action.busy}
                            onClick={async () =>
                              (await action.run(() =>
                                orgApi.members.update(m.id, { active: true }),
                              )) && reload()
                            }
                          >
                            <UserCheck /> Reactivate
                          </Button>
                        ) : (
                          <Button
                            size="xs"
                            variant="destructive"
                            disabled={action.busy}
                            onClick={async () => {
                              if (
                                !window.confirm(
                                  `Deactivate ${m.name}? They are signed out everywhere and cannot sign in.`,
                                )
                              )
                                return;
                              if (
                                await action.run(() =>
                                  orgApi.members.update(m.id, {
                                    active: false,
                                  }),
                                )
                              )
                                reload();
                            }}
                          >
                            <UserX /> Deactivate
                          </Button>
                        )}
                      </div>
                    )}
                    {editing === m.id && (
                      <MemberEditor
                        me={me}
                        member={m}
                        onDone={() => {
                          setEditing(null);
                          reload();
                        }}
                      />
                    )}
                  </td>
                </tr>
              ))}
              {data?.items.length === 0 && (
                <tr>
                  <td
                    colSpan={6}
                    className="px-3 py-6 text-center text-muted-foreground"
                  >
                    Nobody matches.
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
      </section>
    </div>
  );
}
