"use client";

import {
  Building2,
  ChevronDown,
  LogOut,
  ShieldOff,
  UserRound,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { Button } from "@/components/ui/button";
import { PERMISSION_LABEL, ROLE_LABEL, type Permission } from "@/lib/auth";
import { cn } from "@/lib/utils";

/** A clear "you can't do this" state: what is missing, the caller's role, who can help. */
export function AccessDenied({
  permission,
  title = "You don't have access to this",
  children,
}: {
  permission?: Permission;
  title?: string;
  children?: ReactNode;
}) {
  const { me } = useAuth();
  return (
    <div
      role="alert"
      className="mx-auto flex max-w-lg flex-col items-center gap-3 rounded-lg border border-border bg-card/60 px-6 py-10 text-center"
    >
      <ShieldOff className="size-6 text-muted-foreground" aria-hidden />
      <h2 className="text-sm font-semibold">{title}</h2>
      <p className="text-xs text-muted-foreground">
        {permission ? (
          <>
            This needs the permission{" "}
            <span className="font-medium text-foreground">
              {PERMISSION_LABEL[permission]}
            </span>
            {", "}
          </>
        ) : null}
        and you are signed in as{" "}
        <span className="font-medium text-foreground">
          {me ? ROLE_LABEL[me.user.role] : "—"}
        </span>
        {me ? ` in ${me.organization.name}` : ""}. Ask an organization admin if
        you need it.
      </p>
      {children}
      <Link
        href="/settings?tab=roles"
        className="text-xs text-primary underline-offset-4 hover:underline"
      >
        See what each role can do
      </Link>
    </div>
  );
}

/** Renders children only when the caller holds `permission` (optionally on `siteId`). */
export function RequirePermission({
  permission,
  siteId,
  children,
  fallback,
}: {
  permission: Permission;
  siteId?: string | null;
  children: ReactNode;
  fallback?: ReactNode;
}) {
  const { can } = useAuth();
  if (can(permission, siteId)) return <>{children}</>;
  return <>{fallback ?? <AccessDenied permission={permission} />}</>;
}

/** Header site picker. Views list only the chosen site; the API checks every request. */
export function SiteSelector() {
  const { me, siteId, setSiteId } = useAuth();
  if (!me) return null;
  const live = me.sites.filter((s) => !s.archived || s.id === siteId);
  if (live.length === 0) {
    return (
      <span className="text-[11px] text-muted-foreground">
        No sites assigned
      </span>
    );
  }
  return (
    <label className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
      <Building2 className="size-3.5" aria-hidden />
      <span className="sr-only">Site</span>
      <select
        aria-label="Site"
        className="h-7 max-w-44 rounded-md border border-input bg-background/60 px-1.5 text-xs text-foreground"
        value={siteId ?? ""}
        onChange={(e) => setSiteId(e.target.value || null)}
      >
        <option value="">
          {live.length === 1 ? live[0].name : `All sites (${live.length})`}
        </option>
        {live.length > 1 &&
          live.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name} · {s.code}
              {s.archived ? " (archived)" : ""}
            </option>
          ))}
      </select>
    </label>
  );
}

/** Who is signed in, their role and organization, and sign-out. */
export function UserMenu() {
  const { me, signOut } = useAuth();
  const [open, setOpen] = useState(false);
  const panel = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (panel.current && !panel.current.contains(e.target as Node))
        setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  if (!me) return null;
  return (
    <div className="relative" ref={panel}>
      <Button
        variant="outline"
        size="sm"
        aria-expanded={open}
        aria-haspopup="menu"
        onClick={() => setOpen((o) => !o)}
        className="max-w-48"
      >
        <UserRound />
        <span className="hidden truncate sm:inline">{me.user.name}</span>
        <ChevronDown className="size-3" />
      </Button>
      {open && (
        <div
          role="menu"
          className="absolute right-0 top-9 z-30 w-64 rounded-lg border border-border bg-popover p-3 shadow-lg"
        >
          <p className="truncate text-sm font-medium">{me.user.name}</p>
          <p className="truncate text-xs text-muted-foreground">
            {me.user.email}
          </p>
          <div className="mt-2 flex flex-wrap gap-1.5">
            <RoleBadge role={me.user.role} />
            <span className="rounded-md border border-border px-1.5 py-0.5 text-[11px] text-muted-foreground">
              {me.organization.name}
            </span>
          </div>
          <p className="mt-2 text-[11px] text-muted-foreground">
            {me.all_sites
              ? "All sites"
              : `${me.sites.length} site${me.sites.length === 1 ? "" : "s"}`}
            {" · "}
            {me.permissions.length} permissions
          </p>
          <div className="mt-3 flex flex-col gap-1 border-t border-border pt-2">
            <Link
              role="menuitem"
              href="/settings?tab=account"
              className="rounded px-1.5 py-1 text-xs hover:bg-secondary"
              onClick={() => setOpen(false)}
            >
              Account and password
            </Link>
            <Link
              role="menuitem"
              href="/settings?tab=roles"
              className="rounded px-1.5 py-1 text-xs hover:bg-secondary"
              onClick={() => setOpen(false)}
            >
              What my role can do
            </Link>
            <button
              type="button"
              role="menuitem"
              className="flex items-center gap-1.5 rounded px-1.5 py-1 text-left text-xs hover:bg-secondary"
              onClick={() => void signOut()}
            >
              <LogOut className="size-3.5" aria-hidden /> Sign out
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

const ROLE_TONE: Record<string, string> = {
  org_admin: "border-primary/50 text-primary",
  site_manager: "border-accent/50 text-accent",
};

export function RoleBadge({
  role,
  className,
}: {
  role: keyof typeof ROLE_LABEL;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-md border border-border px-1.5 py-0.5 text-[11px] font-medium",
        ROLE_TONE[role],
        className,
      )}
    >
      {ROLE_LABEL[role]}
    </span>
  );
}
