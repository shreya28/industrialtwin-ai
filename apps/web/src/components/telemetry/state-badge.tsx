import { AlertOctagon, AlertTriangle, CheckCircle2, CircleSlash, TrendingUp } from "lucide-react";

import type { MachineState } from "@/lib/api";
import { cn } from "@/lib/utils";

// Fixed status palette (never reused for data series). Always paired with an icon and a
// label, so state is never conveyed by colour alone.
export const STATE_STYLE: Record<
  MachineState,
  { label: string; color: string; Icon: typeof CheckCircle2 }
> = {
  normal: { label: "Normal", color: "#0ca30c", Icon: CheckCircle2 },
  degraded: { label: "Degraded", color: "#fab219", Icon: TrendingUp },
  warning: { label: "Warning", color: "#ec835a", Icon: AlertTriangle },
  critical: { label: "Critical", color: "#d03b3b", Icon: AlertOctagon },
  offline: { label: "Offline", color: "#7d879b", Icon: CircleSlash },
};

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
