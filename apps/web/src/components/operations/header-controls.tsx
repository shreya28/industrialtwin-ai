"use client";

import { Bell, CheckCheck, UserRound } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { SeverityBadge, useActingUser, useUsers } from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { useLiveStream, type LiveEvent } from "@/lib/live";
import { formatDate, ops, type Notification } from "@/lib/operations";
import { cn } from "@/lib/utils";

const POLL_MS = 30_000;

/**
 * Who the browser acts as. There is no sign-in yet (milestone 8): the choice attributes
 * changes and picks whose notifications are shown, and is not access control.
 */
function ActingAs() {
  const [actor, setActor] = useActingUser();
  const { users } = useUsers();
  // A deactivated or deleted user would make every request fail with 422: drop it.
  useEffect(() => {
    if (actor && users.length > 0 && !users.some((u) => u.id === actor)) setActor(null);
  }, [actor, users, setActor]);
  return (
    <label
      className="hidden items-center gap-1.5 text-[11px] text-muted-foreground lg:flex"
      title="Not signed in: this only labels your actions and selects your notifications"
    >
      <UserRound className="size-3.5" aria-hidden />
      <span className="sr-only">Acting as</span>
      <select
        aria-label="Acting as (not authenticated)"
        className="h-7 max-w-40 rounded-md border border-input bg-background/60 px-1.5 text-xs text-foreground"
        value={actor ?? ""}
        onChange={(e) => setActor(e.target.value || null)}
      >
        <option value="">Acting as: nobody</option>
        {users.map((u) => (
          <option key={u.id} value={u.id}>
            {u.name} ({u.role})
          </option>
        ))}
      </select>
    </label>
  );
}

function NotificationBell() {
  const [actor] = useActingUser();
  const [unread, setUnread] = useState(0);
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<Notification[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const panel = useRef<HTMLDivElement>(null);

  const refresh = useCallback(async () => {
    if (!actor) return; // nothing to show: rendered as zero below
    try {
      const count = await ops.notifications.unread();
      setUnread(count.unread);
      if (open) setItems((await ops.notifications.list({ limit: 15 })).items);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Notifications unavailable");
    }
  }, [actor, open]);

  useEffect(() => {
    const tick = () => void refresh();
    const first = setTimeout(tick, 0);
    const timer = setInterval(tick, POLL_MS);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [refresh]);

  useLiveStream(
    useCallback(
      (event: LiveEvent) => {
        if (event.type === "notifications" && actor && event.recipients.includes(actor)) {
          void refresh();
        }
      },
      [actor, refresh],
    ),
  );

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (panel.current && !panel.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  const shownUnread = actor ? unread : 0;
  const shownItems = actor ? items : null;

  const markRead = async (n: Notification) => {
    if (n.read_at) return;
    await ops.notifications.read(n.id).catch(() => undefined);
    void refresh();
  };

  return (
    <div className="relative" ref={panel}>
      <Button
        variant="outline"
        size="icon-sm"
        aria-label={`Notifications${shownUnread ? `, ${shownUnread} unread` : ""}`}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <Bell />
        {shownUnread > 0 && (
          <span className="absolute -right-1 -top-1 min-w-4 rounded-full bg-destructive px-1 text-center font-mono text-[10px] leading-4 text-white">
            {shownUnread > 99 ? "99+" : shownUnread}
          </span>
        )}
      </Button>
      {open && (
        <div
          role="dialog"
          aria-label="Notifications"
          className="absolute right-0 top-9 z-30 w-[min(22rem,calc(100vw-2rem))] rounded-lg border border-border bg-popover shadow-lg"
        >
          <div className="flex items-center justify-between border-b border-border px-3 py-2">
            <p className="text-xs font-semibold">Notifications</p>
            {actor && shownUnread > 0 && (
              <Button
                size="xs"
                variant="ghost"
                onClick={async () => {
                  await ops.notifications.readAll().catch(() => undefined);
                  void refresh();
                }}
              >
                <CheckCheck /> Mark all read
              </Button>
            )}
          </div>
          <div className="max-h-96 overflow-y-auto">
            {!actor && (
              <p className="p-3 text-xs text-muted-foreground">
                Choose who you are acting as (top bar, or Operations → Team) to see your
                notifications.
              </p>
            )}
            {error && <p className="p-3 text-xs text-destructive">{error}</p>}
            {actor && shownItems?.length === 0 && (
              <p className="p-3 text-xs text-muted-foreground">No notifications yet.</p>
            )}
            {actor && shownItems === null && !error && (
              <p className="p-3 text-xs text-muted-foreground">Loading…</p>
            )}
            {shownItems?.map((n) => {
              const body = (
                <>
                  <div className="flex items-start gap-2">
                    {!n.read_at && (
                      <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" aria-label="unread" />
                    )}
                    <p className={cn("text-xs", n.read_at ? "text-muted-foreground" : "font-medium")}>
                      {n.title}
                    </p>
                  </div>
                  <div className="mt-1 flex items-center gap-2">
                    <SeverityBadge severity={n.severity} className="h-5 text-[10px]" />
                    <span className="text-[10px] text-muted-foreground">{formatDate(n.created_at)}</span>
                  </div>
                </>
              );
              return (
                <div key={n.id} className="border-b border-border/60 px-3 py-2 last:border-0 hover:bg-secondary/40">
                  {n.link ? (
                    <Link
                      href={n.link}
                      onClick={() => {
                        void markRead(n);
                        setOpen(false);
                      }}
                      className="block"
                    >
                      {body}
                    </Link>
                  ) : (
                    <button type="button" className="block w-full text-left" onClick={() => void markRead(n)}>
                      {body}
                    </button>
                  )}
                </div>
              );
            })}
          </div>
          <p className="border-t border-border px-3 py-1.5 text-[10px] text-muted-foreground">
            In-app only. Email and push delivery are not connected.
          </p>
        </div>
      )}
    </div>
  );
}

export function OpsHeaderControls() {
  return (
    <>
      <ActingAs />
      <NotificationBell />
    </>
  );
}
