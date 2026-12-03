"use client";

import { AlertTriangle, ClipboardPlus, Loader2, RefreshCw } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { SourcesList, WorkOrderDraftCard } from "@/components/copilot/answer";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/components/auth/auth-provider";
import { ApiError } from "@/lib/api";
import {
  copilotApi,
  copilotHref,
  type MaintenanceAssist,
  type PageContext,
  type PredictiveRec,
  type WorkOrderDraft,
} from "@/lib/copilot";
import { formatDate } from "@/lib/operations";

function evidenceText(evidence: Record<string, unknown>): string[] {
  return Object.entries(evidence)
    .filter(([, v]) => v !== null && v !== undefined && typeof v !== "object")
    .slice(0, 6)
    .map(([k, v]) => `${k.replaceAll("_", " ")}: ${typeof v === "number" ? Math.round(v * 1000) / 1000 : String(v)}`);
}

function PredictiveCard({ rec, canCreate }: { rec: PredictiveRec; canCreate: boolean }) {
  const [draft, setDraft] = useState<WorkOrderDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function prepare() {
    setBusy(true);
    setError(null);
    try {
      const due = rec.due_at ? Math.max(1, Math.round((Date.parse(rec.due_at) - Date.now()) / 3_600_000)) : undefined;
      setDraft(
        await copilotApi.draft({
          machine: rec.tag,
          title: rec.title,
          issue: rec.issue,
          recommended_action: rec.recommended_action,
          priority: rec.priority,
          recommendation_key: rec.key,
          ...(due ? { due_in_hours: due } : {}),
        }),
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not prepare the draft");
    } finally {
      setBusy(false);
    }
  }
  return (
    <li className="space-y-2 rounded-lg border border-border bg-card/60 p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-accent">{rec.tag}</span>
        <span className="rounded border border-border px-1.5 py-0.5 capitalize">{rec.priority}</span>
        <span className="text-muted-foreground">{rec.kind}</span>
        {rec.simulated && <span className="text-muted-foreground">· simulated data</span>}
        {rec.due_at && <span className="ml-auto text-muted-foreground">due {formatDate(rec.due_at)}</span>}
      </div>
      <p className="text-sm font-medium">{rec.title}</p>
      <p className="text-muted-foreground">{rec.issue}</p>
      <p>
        <span className="text-muted-foreground">Recommended: </span>
        {rec.recommended_action}
      </p>
      <details>
        <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
          Evidence (model prediction)
        </summary>
        <ul className="mt-1 list-disc pl-5 text-muted-foreground">
          {evidenceText(rec.evidence).map((e) => (
            <li key={e}>{e}</li>
          ))}
        </ul>
      </details>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" asChild>
          <Link href={copilotHref({}, `Explain the evidence for maintenance on ${rec.tag}`)}>Ask why</Link>
        </Button>
        {canCreate && !draft && (
          <Button size="sm" variant="outline" onClick={prepare} disabled={busy}>
            {busy ? <Loader2 className="animate-spin" aria-hidden /> : <ClipboardPlus aria-hidden />}
            Draft work order
          </Button>
        )}
        {error && <span className="text-destructive">{error}</span>}
      </div>
      {draft && <WorkOrderDraftCard draft={draft} />}
    </li>
  );
}

export function MaintenanceAssistPanel({ context }: { context: PageContext }) {
  const { siteId } = useAuth();
  const [data, setData] = useState<MaintenanceAssist | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const scope = useMemo(
    () =>
      context.machine_id
        ? { machine_id: context.machine_id }
        : context.site_id || siteId
          ? { site_id: context.site_id ?? siteId ?? undefined }
          : {},
    [context.machine_id, context.site_id, siteId],
  );
  const [reloads, setReloads] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    copilotApi
      .maintenance(scope, controller.signal)
      .then((d) => {
        setData(d);
        setError(null);
        setLoading(false);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setError(err instanceof ApiError ? err.message : "Could not load maintenance recommendations");
        setLoading(false);
      });
    return () => controller.abort();
  }, [scope, reloads]);

  const load = () => {
    setLoading(true);
    setError(null);
    setReloads((n) => n + 1);
  };

  if (loading && !data) return <p className="text-xs text-muted-foreground">Loading maintenance recommendations…</p>;
  if (error)
    return (
      <p className="flex items-center gap-2 text-xs text-destructive">
        <AlertTriangle className="size-3.5" aria-hidden /> {error}
        <Button size="sm" variant="outline" onClick={load}>
          Retry
        </Button>
      </p>
    );
  if (!data) return null;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="max-w-2xl text-xs text-muted-foreground">
          What the predictive-maintenance models and analytics recommend now, with their evidence,
          beside the work orders already open. Drafting a work order creates nothing until you
          confirm it.
          {!data.can_create_work_orders && " Your role can view recommendations but not create work orders."}
        </p>
        <Button size="sm" variant="outline" onClick={load} disabled={loading}>
          <RefreshCw className={loading ? "animate-spin" : undefined} aria-hidden /> Refresh
        </Button>
      </div>
      {data.unavailable.map((u) => (
        <p key={u} className="text-xs text-warning">
          {u}
        </p>
      ))}
      <section className="space-y-2">
        <h2 className="text-sm font-semibold">Predictive maintenance ({data.predictive.length})</h2>
        {data.predictive.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            No model recommendation without a work order. Machines need a trained model and recent
            readings to be assessed.
          </p>
        ) : (
          <ul className="grid gap-3 lg:grid-cols-2">
            {data.predictive.map((r) => (
              <PredictiveCard key={r.key} rec={r} canCreate={data.can_create_work_orders} />
            ))}
          </ul>
        )}
      </section>
      <section className="space-y-2">
        <h2 className="text-sm font-semibold">Operational recommendations ({data.operational.length})</h2>
        {data.operational.length === 0 ? (
          <p className="text-xs text-muted-foreground">No open operational recommendation.</p>
        ) : (
          <ul className="space-y-1.5 text-xs">
            {data.operational.map((r) => (
              <li key={r.ref} className="flex flex-wrap gap-x-2 rounded-md border border-border bg-card/40 px-3 py-2">
                <span className="font-mono text-accent">{r.ref}</span>
                <span className="font-mono">{r.tag}</span>
                <span className="font-medium">{r.title}</span>
                <span className="text-muted-foreground">
                  {r.severity} · confidence {r.confidence}
                  {r.work_order ? ` · ${r.work_order}` : ""}
                </span>
                {r.evidence && <span className="w-full text-muted-foreground">{r.evidence}</span>}
              </li>
            ))}
          </ul>
        )}
        <Link href="/analytics?tab=insights" className="text-xs text-accent hover:underline">
          Manage in Analytics
        </Link>
      </section>
      <section className="space-y-2">
        <h2 className="text-sm font-semibold">Open work orders ({data.open_work_orders.length})</h2>
        {data.open_work_orders.length === 0 ? (
          <p className="text-xs text-muted-foreground">No open work orders.</p>
        ) : (
          <div className="overflow-x-auto rounded-lg border border-border">
            <table className="w-full text-left text-xs">
              <thead className="bg-secondary/40 text-muted-foreground">
                <tr>
                  <th className="px-3 py-1.5 font-medium">Order</th>
                  <th className="px-3 py-1.5 font-medium">Machine</th>
                  <th className="px-3 py-1.5 font-medium">Title</th>
                  <th className="px-3 py-1.5 font-medium">Priority</th>
                  <th className="px-3 py-1.5 font-medium">Status</th>
                  <th className="px-3 py-1.5 font-medium">Due</th>
                </tr>
              </thead>
              <tbody>
                {data.open_work_orders.map((w) => (
                  <tr key={w.ref} className="border-t border-border">
                    <td className="px-3 py-1.5 font-mono text-accent">{w.ref}</td>
                    <td className="px-3 py-1.5 font-mono">{w.tag}</td>
                    <td className="max-w-80 truncate px-3 py-1.5">{w.title}</td>
                    <td className="px-3 py-1.5 capitalize">{w.priority}</td>
                    <td className="px-3 py-1.5">{w.status}</td>
                    <td className={w.overdue ? "px-3 py-1.5 text-destructive" : "px-3 py-1.5"}>
                      {formatDate(w.due_at)}
                      {w.overdue ? " · overdue" : ""}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <SourcesList sources={data.sources} />
    </div>
  );
}
