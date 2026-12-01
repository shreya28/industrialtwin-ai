import {
  AlertOctagon,
  CircleHelp,
  ScanSearch,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";

import type { AnomalySeverity, AnomalyStatus } from "@/lib/api";
import { SEVERITY_META, STATUS_META } from "@/lib/anomalies";
import { cn } from "@/lib/utils";

const STATUS_ICON: Record<AnomalyStatus, typeof ShieldCheck> = {
  known_operating: ShieldCheck,
  known_fault: TriangleAlert,
  uncertain: CircleHelp,
  unseen_pattern: ScanSearch,
};

const base =
  "inline-flex items-center gap-1.5 rounded-md border border-border bg-background/60 px-2 py-0.5 text-xs font-medium whitespace-nowrap";

/** Known / unseen / uncertain: icon + label (never colour alone). */
export function StatusBadge({
  status,
  className,
}: {
  status: AnomalyStatus;
  className?: string;
}) {
  const Icon = STATUS_ICON[status];
  const meta = STATUS_META[status];
  return (
    <span className={cn(base, className)} title={meta.help}>
      <Icon className="size-3.5" style={{ color: meta.color }} aria-hidden />
      {meta.label}
    </span>
  );
}

export function SeverityBadge({
  severity,
  className,
}: {
  severity: AnomalySeverity;
  className?: string;
}) {
  const meta = SEVERITY_META[severity];
  const Icon =
    severity === "normal"
      ? ShieldCheck
      : severity === "warning"
        ? TriangleAlert
        : AlertOctagon;
  return (
    <span className={cn(base, className)}>
      <Icon className="size-3.5" style={{ color: meta.color }} aria-hidden />
      {meta.label}
    </span>
  );
}
