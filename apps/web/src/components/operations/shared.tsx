"use client";

import {
  AlertOctagon,
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  FlaskConical,
  Info,
  OctagonAlert,
} from "lucide-react";
import { useCallback, useEffect, useState, type ComponentProps, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { ACTING_USER_EVENT, ACTING_USER_KEY, actingUserId } from "@/lib/api";
import {
  ops,
  PRIORITY_LABEL,
  SEVERITY_META,
  STATUS_LABEL,
  type Priority,
  type Severity,
  type User,
} from "@/lib/operations";
import { cn } from "@/lib/utils";

const chip =
  "inline-flex items-center gap-1.5 rounded-md border border-border bg-background/60 px-2 py-0.5 text-xs font-medium whitespace-nowrap";

const SEVERITY_ICON: Record<Severity, typeof Info> = {
  info: Info,
  warning: AlertTriangle,
  high: OctagonAlert,
  critical: AlertOctagon,
};

/** Severity: icon + label in the reserved status palette (never colour alone). */
export function SeverityBadge({ severity, className }: { severity: Severity; className?: string }) {
  const meta = SEVERITY_META[severity];
  const Icon = SEVERITY_ICON[severity];
  return (
    <span className={cn(chip, className)}>
      <Icon className="size-3.5" style={{ color: meta.color }} aria-hidden />
      {meta.label}
    </span>
  );
}

const STATUS_DOT: Record<string, string> = {
  active: "bg-destructive",
  open: "bg-destructive",
  acknowledged: "bg-warning",
  investigating: "bg-warning",
  pending: "bg-muted-foreground",
  scheduled: "bg-primary",
  in_progress: "bg-warning",
  resolved: "bg-success",
  completed: "bg-success",
  closed: "bg-muted-foreground",
  cancelled: "bg-muted-foreground",
};

export function StatusChip({ status, className }: { status: string; className?: string }) {
  return (
    <span className={cn(chip, className)}>
      <span className={cn("size-1.5 rounded-full", STATUS_DOT[status] ?? "bg-muted-foreground")} aria-hidden />
      {STATUS_LABEL[status] ?? status}
    </span>
  );
}

export function PriorityChip({ priority }: { priority: Priority }) {
  const sev: Record<Priority, Severity> = {
    low: "info",
    medium: "warning",
    high: "high",
    urgent: "critical",
  };
  const Icon = SEVERITY_ICON[sev[priority]];
  return (
    <span className={chip}>
      <Icon className="size-3.5" style={{ color: SEVERITY_META[sev[priority]].color }} aria-hidden />
      {PRIORITY_LABEL[priority]}
    </span>
  );
}

/** Marks data that came from the simulator rather than real sensors. */
export function SimulatedChip({ simulated }: { simulated: boolean }) {
  if (!simulated) return null;
  return (
    <span className={cn(chip, "text-muted-foreground")} title="Raised from simulated telemetry, not a real sensor">
      <FlaskConical className="size-3" aria-hidden />
      Simulated
    </span>
  );
}

// --- acting user ---------------------------------------------------------------------------

/** The user this browser acts as (localStorage, shared across components and tabs). */
export function useActingUser(): [string | null, (id: string | null) => void] {
  const [id, setId] = useState<string | null>(null);
  useEffect(() => {
    const sync = () => setId(actingUserId());
    sync();
    window.addEventListener(ACTING_USER_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(ACTING_USER_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);
  const set = useCallback((next: string | null) => {
    try {
      if (next) window.localStorage.setItem(ACTING_USER_KEY, next);
      else window.localStorage.removeItem(ACTING_USER_KEY);
    } catch {
      // storage unavailable: the choice lasts until reload
    }
    setId(next);
    window.dispatchEvent(new Event(ACTING_USER_EVENT));
  }, []);
  return [id, set];
}

/** Active users for assignment pickers; `reload` after adding people. */
export function useUsers(): { users: User[]; reload: () => void; error: string | null } {
  const [users, setUsers] = useState<User[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    ops.users
      .list({ active: true, limit: 100 }, controller.signal)
      .then((p) => {
        setUsers(p.items);
        setError(null);
      })
      .catch((e: unknown) => {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Failed to load users");
      });
    return () => controller.abort();
  }, [tick]);
  return { users, reload: () => setTick((t) => t + 1), error };
}

// --- form controls -------------------------------------------------------------------------

const control =
  "h-8 rounded-md border border-input bg-background/60 px-2 text-sm text-foreground outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40 disabled:opacity-50";

export function Select({ className, ...props }: ComponentProps<"select">) {
  return <select className={cn(control, "pr-6", className)} {...props} />;
}

export function Input({ className, ...props }: ComponentProps<"input">) {
  return <input className={cn(control, className)} {...props} />;
}

export function TextArea({ className, ...props }: ComponentProps<"textarea">) {
  return <textarea className={cn(control, "h-auto min-h-16 py-1.5", className)} {...props} />;
}

export function Field({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return (
    <label className={cn("flex flex-col gap-1 text-[11px] text-muted-foreground", className)}>
      {label}
      {children}
    </label>
  );
}

export function UserSelect({
  users,
  value,
  onChange,
  placeholder = "Unassigned",
  ...rest
}: {
  users: User[];
  value: string | null;
  onChange: (id: string | null) => void;
  placeholder?: string;
} & Omit<ComponentProps<"select">, "value" | "onChange">) {
  return (
    <Select value={value ?? ""} onChange={(e) => onChange(e.target.value || null)} {...rest}>
      <option value="">{placeholder}</option>
      {users.map((u) => (
        <option key={u.id} value={u.id}>
          {u.name} · {u.role}
        </option>
      ))}
    </Select>
  );
}

export function ErrorNote({ error }: { error: string | null }) {
  if (!error) return null;
  return (
    <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
      {error}
    </p>
  );
}

export function Pager({
  total,
  limit,
  offset,
  onChange,
}: {
  total: number;
  limit: number;
  offset: number;
  onChange: (offset: number) => void;
}) {
  if (total <= limit && offset === 0) {
    return <p className="text-[11px] text-muted-foreground">{total} total</p>;
  }
  const page = Math.floor(offset / limit) + 1;
  const pages = Math.max(1, Math.ceil(total / limit));
  return (
    <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
      <span>
        {offset + 1}–{Math.min(offset + limit, total)} of {total}
      </span>
      <Button
        size="icon-xs"
        variant="outline"
        aria-label="Previous page"
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - limit))}
      >
        <ChevronLeft />
      </Button>
      <span>
        {page} / {pages}
      </span>
      <Button
        size="icon-xs"
        variant="outline"
        aria-label="Next page"
        disabled={offset + limit >= total}
        onClick={() => onChange(offset + limit)}
      >
        <ChevronRight />
      </Button>
    </div>
  );
}

/** Run an API action with a busy flag and an error message. */
export function useAction(): {
  busy: boolean;
  error: string | null;
  run: <T>(fn: () => Promise<T>) => Promise<T | undefined>;
  clear: () => void;
} {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = useCallback(async <T,>(fn: () => Promise<T>) => {
    setBusy(true);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed");
      return undefined;
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, error, run, clear: () => setError(null) };
}
