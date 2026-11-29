"use client";

import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api, type HealthResponse } from "@/lib/api";
import { config } from "@/lib/config";
import { cn } from "@/lib/utils";

type State =
  | { kind: "loading" }
  | { kind: "ok"; data: HealthResponse; checkedAt: Date }
  | { kind: "error"; message: string; checkedAt: Date };

function Dot({ tone }: { tone: "ok" | "warn" | "down" | "idle" }) {
  return (
    <span
      className={cn(
        "inline-block size-2 rounded-full",
        tone === "ok" && "bg-success shadow-[0_0_8px] shadow-success/60",
        tone === "warn" && "bg-warning",
        tone === "down" && "bg-destructive",
        tone === "idle" && "animate-pulse bg-muted-foreground",
      )}
      aria-hidden
    />
  );
}

/** Live health of the API and its dependencies, read from GET /api/v1/health. */
export function SystemStatus() {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [requestId, setRequestId] = useState(0);

  // State is only set in the promise callbacks, after the request settles.
  useEffect(() => {
    const controller = new AbortController();
    api.health(controller.signal).then(
      (data) => setState({ kind: "ok", data, checkedAt: new Date() }),
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setState({
          kind: "error",
          message: err instanceof Error ? err.message : "Unknown error",
          checkedAt: new Date(),
        });
      },
    );
    return () => controller.abort();
  }, [requestId]);

  const refresh = useCallback(() => {
    setState({ kind: "loading" });
    setRequestId((n) => n + 1);
  }, []);

  const overall =
    state.kind === "ok"
      ? state.data.status === "ok"
        ? { label: "Operational", tone: "ok" as const }
        : { label: "Degraded", tone: "warn" as const }
      : state.kind === "error"
        ? { label: "Offline", tone: "down" as const }
        : { label: "Checking", tone: "idle" as const };

  return (
    <Card className="border border-border bg-card/80 ring-0">
      <CardHeader>
        <CardTitle className="text-base">Platform status</CardTitle>
        <CardDescription className="font-mono text-xs">{config.apiBaseUrl}</CardDescription>
        <CardAction>
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={refresh}
            disabled={state.kind === "loading"}
            aria-label="Refresh status"
          >
            <RefreshCw className={cn("size-4", state.kind === "loading" && "animate-spin")} />
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex items-center gap-2">
          <Dot tone={overall.tone} />
          <span className="text-sm font-medium">{overall.label}</span>
          {state.kind === "ok" && (
            <Badge variant="outline" className="ml-auto font-mono text-[10px]">
              v{state.data.version} · {state.data.environment}
            </Badge>
          )}
        </div>

        <ul className="divide-y divide-border rounded-md border border-border">
          <li className="flex items-center gap-3 px-3 py-2.5 text-sm">
            <Dot tone={state.kind === "ok" ? "ok" : state.kind === "error" ? "down" : "idle"} />
            <span className="flex-1">API service</span>
            <span className="font-mono text-xs text-muted-foreground">
              {state.kind === "error" ? state.message : state.kind === "ok" ? "reachable" : "…"}
            </span>
          </li>
          {state.kind === "ok" &&
            state.data.dependencies.map((dep) => (
              <li key={dep.name} className="flex items-center gap-3 px-3 py-2.5 text-sm">
                <Dot tone={dep.status === "ok" ? "ok" : "down"} />
                <span className="flex-1 capitalize">{dep.name}</span>
                <span className="font-mono text-xs text-muted-foreground">
                  {dep.status === "ok" ? `${dep.latency_ms?.toFixed(1)} ms` : (dep.detail ?? "unavailable")}
                </span>
              </li>
            ))}
        </ul>

        {state.kind !== "loading" && (
          <p className="font-mono text-[11px] text-muted-foreground">
            Checked {state.checkedAt.toLocaleTimeString()}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
