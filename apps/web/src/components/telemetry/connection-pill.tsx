import type { ConnectionState } from "@/lib/live";
import { cn } from "@/lib/utils";

const TEXT: Record<ConnectionState, string> = {
  connecting: "Connecting",
  open: "Live",
  reconnecting: "Reconnecting",
};

/** Shows whether the WebSocket stream is connected. */
export function ConnectionPill({ state }: { state: ConnectionState }) {
  return (
    <span
      className="inline-flex items-center gap-2 rounded-md border border-border px-2.5 py-1 font-mono text-[10px] uppercase tracking-wider"
      role="status"
    >
      <span
        aria-hidden
        className={cn(
          "size-2 rounded-full",
          state === "open" ? "animate-pulse bg-success" : "bg-warning",
        )}
      />
      {TEXT[state]}
    </span>
  );
}
