import { AlertOctagon, AlertTriangle, ShieldCheck } from "lucide-react";

import type { RiskLevel } from "@/lib/api";
import { formatScore, RISK_COLOR, RISK_LABEL } from "@/lib/predictions";
import { cn } from "@/lib/utils";

const RISK_ICON: Record<RiskLevel, typeof ShieldCheck> = {
  low: ShieldCheck,
  elevated: AlertTriangle,
  high: AlertOctagon,
};

/** Failure-risk level: icon + label (+ model score), never colour alone. */
export function RiskBadge({
  level,
  score,
  className,
}: {
  level: RiskLevel;
  /** Model risk score 0..1 (not a calibrated probability). */
  score?: number;
  className?: string;
}) {
  const Icon = RISK_ICON[level];
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md border border-border bg-background/60 px-2 py-0.5 text-xs font-medium whitespace-nowrap",
        className,
      )}
    >
      <Icon className="size-3.5" style={{ color: RISK_COLOR[level] }} aria-hidden />
      {RISK_LABEL[level]}
      {score !== undefined && (
        <span
          className="font-mono tabular-nums text-muted-foreground"
          title="Model risk score (0–1), not a probability"
        >
          {formatScore(score)}
        </span>
      )}
    </span>
  );
}
