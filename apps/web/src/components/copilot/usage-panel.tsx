"use client";

import { AlertTriangle } from "lucide-react";
import { useEffect, useState } from "react";

import { Tile } from "@/components/analytics/shared";
import { useAuth } from "@/components/auth/auth-provider";
import { Select } from "@/components/operations/shared";
import { ApiError } from "@/lib/api";
import { copilotApi, fmtTokens, fmtUsd, type CopilotStatus, type Usage } from "@/lib/copilot";

export function UsagePanel({ status }: { status: CopilotStatus | null }) {
  const { can } = useAuth();
  const orgAllowed = can("org.manage");
  const [scope, setScope] = useState<"me" | "organization">("me");
  const [days, setDays] = useState(7);
  const [usage, setUsage] = useState<Usage | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    copilotApi
      .usage(scope, days, controller.signal)
      .then((u) => {
        setUsage(u);
        setError(null);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err instanceof ApiError ? err.message : "Could not load usage");
      });
    return () => controller.abort();
  }, [scope, days]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <label className="space-y-1 text-[11px] text-muted-foreground">
          <span className="block">Scope</span>
          <Select value={scope} onChange={(e) => setScope(e.target.value as "me" | "organization")} className="w-44">
            <option value="me">My usage</option>
            {orgAllowed && <option value="organization">Whole organization</option>}
          </Select>
        </label>
        <label className="space-y-1 text-[11px] text-muted-foreground">
          <span className="block">Period</span>
          <Select value={days} onChange={(e) => setDays(Number(e.target.value))} className="w-32">
            {[1, 7, 30, 90].map((d) => (
              <option key={d} value={d}>
                Last {d} day{d === 1 ? "" : "s"}
              </option>
            ))}
          </Select>
        </label>
      </div>
      {status && (
        <p className="text-xs text-muted-foreground">
          {status.configured
            ? `Model ${status.model} (titles: ${status.fast_model}) via ${status.provider}${
                status.server_side_fallback ? ", with the provider's server-side fallback enabled" : ""
              }.`
            : "No language model configured: answers are records-only and cost nothing."}{" "}
          Limits: {status.requests_per_minute} questions per minute, {fmtTokens(status.daily_token_limit)} tokens
          per day per person (then answers switch to records-only).
        </p>
      )}
      {error && (
        <p className="flex items-center gap-2 text-xs text-destructive">
          <AlertTriangle className="size-3.5" aria-hidden /> {error}
        </p>
      )}
      {usage && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
            <Tile label="Requests" value={usage.requests} />
            <Tile label="Tokens" value={fmtTokens(usage.tokens)} />
            <Tile label="Estimated cost" value={fmtUsd(usage.cost_usd)} detail="list prices, USD" />
            <Tile label="Average latency" value={`${(usage.avg_latency_ms / 1000).toFixed(1)} s`} />
            <Tile label="Errors" value={usage.errors} tone={usage.errors ? "warning" : undefined} />
          </div>
          <p className="text-[11px] text-muted-foreground">
            {usage.cost_note} Today you have used {fmtTokens(usage.tokens_used_today)} of{" "}
            {fmtTokens(usage.daily_token_limit)} tokens.
          </p>
          {usage.by_kind.length > 0 ? (
            <div className="overflow-x-auto rounded-lg border border-border">
              <table className="w-full text-left text-xs">
                <thead className="bg-secondary/40 text-muted-foreground">
                  <tr>
                    {["Kind", "Answer", "Requests", "Input", "Output", "Cache read", "Cache write", "Cost", "Latency", "Errors"].map((h) => (
                      <th key={h} className="px-3 py-1.5 font-medium">
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {usage.by_kind.map((b) => (
                    <tr key={`${b.kind}-${b.mode}`} className="border-t border-border font-mono tabular-nums">
                      <td className="px-3 py-1.5 font-sans">{b.kind}</td>
                      <td className="px-3 py-1.5 font-sans">{b.mode === "grounded" ? "records only" : b.mode}</td>
                      <td className="px-3 py-1.5">{b.requests}</td>
                      <td className="px-3 py-1.5">{fmtTokens(b.input_tokens)}</td>
                      <td className="px-3 py-1.5">{fmtTokens(b.output_tokens)}</td>
                      <td className="px-3 py-1.5">{fmtTokens(b.cache_read_tokens)}</td>
                      <td className="px-3 py-1.5">{fmtTokens(b.cache_write_tokens)}</td>
                      <td className="px-3 py-1.5">{fmtUsd(b.cost_usd)}</td>
                      <td className="px-3 py-1.5">{(b.avg_latency_ms / 1000).toFixed(1)} s</td>
                      <td className="px-3 py-1.5">{b.errors}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-xs text-muted-foreground">No copilot use in this period.</p>
          )}
        </>
      )}
    </div>
  );
}
