import { AlertOctagon, AlertTriangle, CheckCircle2, CircleSlash, TrendingUp } from "lucide-react";

import type { MachineState } from "@/lib/api";
import { STATE_COLOR, STATE_LABEL } from "@/lib/status";
import { cn } from "@/lib/utils";

// Fixed status palette (never reused for data series). Always paired with an icon and a
// label, so state is never conveyed by colour alone.
export const STATE_ICON: Record<MachineState, typeof CheckCircle2> = {
  normal: CheckCircle2,
  degraded: TrendingUp,
  warning: AlertTriangle,
  critical: AlertOctagon,
  offline: CircleSlash,
};

export const STATE_STYLE = Object.fromEntries(
  (Object.keys(STATE_COLOR) as MachineState[]).map((s) => [
    s,
    { label: STATE_LABEL[s], color: STATE_COLOR[s], Icon: STATE_ICON[s] },
  ]),
) as Record<MachineState, { label: string; color: string; Icon: typeof CheckCircle2 }>;

export function StateBadge({ state, className }: { state: MachineState; className?: string }) {
  const { label, color, Icon } = STATE_STYLE[state];
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md border border-border bg-background/60 px-2 py-0.5 text-xs font-medium",
        className,
      )}
    >
      <Icon className="size-3.5" style={{ color }} aria-hidden />
      {label}
    </span>
  );
}
