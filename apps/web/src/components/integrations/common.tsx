"use client";

import { CheckCircle2, CircleDashed, CircleX, FlaskConical, Loader2, TriangleAlert, Copy } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { STATUS_LABEL, statusTone, type IntegrationStatus } from "@/lib/integrations";
import { cn } from "@/lib/utils";

const chip =
  "inline-flex items-center gap-1.5 rounded-md border border-border bg-background/60 px-2 py-0.5 text-xs font-medium whitespace-nowrap";

const TONE_ICON = {
  ok: { icon: CheckCircle2, cls: "text-success" },
  warn: { icon: TriangleAlert, cls: "text-warning" },
  bad: { icon: CircleX, cls: "text-destructive" },
  idle: { icon: CircleDashed, cls: "text-muted-foreground" },
} as const;

/** Integration status: icon + label (never colour alone). */
export function IntegrationStatusChip({ status }: { status: IntegrationStatus }) {
  const tone = statusTone(status);
  const { icon: Icon, cls } = status === "connecting" ? { icon: Loader2, cls: "text-warning" } : TONE_ICON[tone];
  return (
    <span className={chip}>
      <Icon className={cn("size-3.5", cls)} aria-hidden />
      {STATUS_LABEL[status]}
    </span>
  );
}

/** Marks a connector or result that uses generated data rather than a real system. */
export function SimulatedTag() {
  return (
    <span className={cn(chip, "text-muted-foreground")} title="Generated data, not a real external system">
      <FlaskConical className="size-3" aria-hidden />
      Simulated
    </span>
  );
}

export function Section({
  title,
  description,
  actions,
  children,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="rounded-lg border border-border bg-card/60 p-4">
      <div className="mb-3 flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold">{title}</h2>
          {description && <p className="text-[11px] text-muted-foreground">{description}</p>}
        </div>
        {actions}
      </div>
      {children}
    </section>
  );
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="rounded-md border border-border bg-background/50 px-3 py-2">
      <p className="text-[11px] text-muted-foreground">{label}</p>
      <p className="font-mono text-lg tabular-nums">{value}</p>
      {hint && <p className="text-[10px] text-muted-foreground">{hint}</p>}
    </div>
  );
}

/** A secret shown exactly once, with a copy button and a plain warning. */
export function OneTimeSecret({ label, value, onDone }: { label: string; value: string; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div role="status" className="space-y-2 rounded-md border border-warning/50 bg-warning/10 p-3 text-xs">
      <p className="font-medium">{label}: copy it now. It will not be shown again.</p>
      <div className="flex items-center gap-2">
        <code className="min-w-0 flex-1 break-all rounded bg-background px-2 py-1 font-mono text-[11px]">{value}</code>
        <Button
          size="xs"
          variant="outline"
          onClick={() => {
            void navigator.clipboard?.writeText(value).then(() => setCopied(true));
          }}
        >
          <Copy aria-hidden /> {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <Button size="xs" variant="secondary" onClick={onDone}>
        I have stored it
      </Button>
    </div>
  );
}

/** Loads `fn` on mount and whenever `deps` change; `reload` refetches. */
export function useLoad<T>(
  fn: (signal: AbortSignal) => Promise<T>,
  deps: unknown[] = [],
): { data: T | null; error: string | null; reload: () => void } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fn(controller.signal).then(
      (v) => {
        setData(v);
        setError(null);
      },
      (e: unknown) => {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Failed to load");
      },
    );
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick, ...deps]);
  return { data, error, reload: () => setTick((t) => t + 1) };
}

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString();
}
