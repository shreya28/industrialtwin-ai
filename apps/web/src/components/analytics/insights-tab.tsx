"use client";

import { BellRing, CheckCircle2, ClipboardList, RefreshCw, XCircle } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { CsvButton, LevelChip } from "@/components/analytics/shared";
import {
  ErrorNote,
  Pager,
  SeverityBadge,
  SimulatedChip,
  TextArea,
  useAction,
} from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import {
  KIND_LABEL,
  RECOMMENDATION_STATUSES,
  analyticsApi,
  fmtNum,
  nextStatuses,
  type Insight,
  type InsightsReport,
  type Recommendation,
  type RecommendationStatus,
} from "@/lib/analytics";
import type { Page } from "@/lib/api";
import { formatDate } from "@/lib/operations";

const PAGE = 20;
const STATUS_TEXT: Record<RecommendationStatus, string> = {
  new: "New",
  accepted: "Accepted",
  rejected: "Rejected",
  completed: "Completed",
};

/** Evidence as label/value pairs (skips nested structures and nulls). */
function evidenceRows(e: Record<string, unknown>): [string, string][] {
  return Object.entries(e)
    .filter(([k, v]) => v !== null && v !== undefined && typeof v !== "object" && !k.startsWith("baseline_"))
    .slice(0, 10)
    .map(([k, v]) => [k.replaceAll("_", " "), String(v)]);
}

function InsightCard({ ins }: { ins: Insight }) {
  return (
    <li className="rounded-lg border border-border bg-card/60 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <SeverityBadge severity={ins.severity} />
        <span className="rounded-md border border-border px-1.5 py-0.5 text-[11px] text-muted-foreground">
          {KIND_LABEL[ins.kind] ?? ins.kind}
        </span>
        <LevelChip label="Confidence" level={ins.confidence} />
        <SimulatedChip simulated={ins.simulated} />
        {ins.already_alerted && (
          <span
            className="inline-flex items-center gap-1 rounded-md border border-border px-1.5 py-0.5 text-[11px] text-muted-foreground"
            title="An open alert already covers this; no separate recommendation is made"
          >
            <BellRing className="size-3" aria-hidden />
            Already alerted
          </span>
        )}
        <Link href={`/machines/${ins.machine_id}`} className="ml-auto font-mono text-xs text-muted-foreground hover:text-foreground">
          {ins.tag} · {ins.site_code}
        </Link>
      </div>
      <p className="mt-2 text-sm font-medium">{ins.title}</p>
      <p className="mt-1 text-xs text-muted-foreground">{ins.explanation}</p>
      <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-0.5 text-[11px] sm:grid-cols-3 lg:grid-cols-5">
        {evidenceRows(ins.evidence).map(([k, v]) => (
          <div key={k} className="flex justify-between gap-2 border-b border-border/60 py-0.5">
            <dt className="text-muted-foreground">{k}</dt>
            <dd className="font-mono tabular-nums">{v}</dd>
          </div>
        ))}
      </dl>
      {(ins.related_alerts.length > 0 || ins.related_anomalies.length > 0) && (
        <p className="mt-2 text-[11px] text-muted-foreground">
          {ins.related_alerts.map((a) => (
            <span key={a.id} className="mr-3">
              Alert: {a.title} ({a.status})
            </span>
          ))}
          {ins.related_anomalies.length > 0 && (
            <Link href="/anomalies" className="hover:text-foreground hover:underline">
              {ins.related_anomalies.length} anomaly episode{ins.related_anomalies.length === 1 ? "" : "s"}
            </Link>
          )}
        </p>
      )}
    </li>
  );
}

function RecommendationCard({ rec, onChanged }: { rec: Recommendation; onChanged: () => void }) {
  const { can } = useAuth();
  const action = useAction();
  const [mode, setMode] = useState<RecommendationStatus | null>(null);
  const [note, setNote] = useState("");
  const [withWorkOrder, setWithWorkOrder] = useState(true);
  const allowed = can("recommendations.manage", rec.site_id);
  const canCreateWo = can("work_orders.manage", rec.site_id);
  const choices = nextStatuses(rec.status);

  const submit = async (status: RecommendationStatus) => {
    const done = await action.run(() =>
      analyticsApi.setStatus(rec.id, {
        status,
        note: note.trim() || undefined,
        create_work_order: status === "accepted" && withWorkOrder && canCreateWo ? true : undefined,
      }),
    );
    if (done) {
      setMode(null);
      setNote("");
      onChanged();
    }
  };

  return (
    <li className="rounded-lg border border-border bg-card/60 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-xs text-muted-foreground">AR-{rec.number}</span>
        <span className="rounded-md border border-border px-1.5 py-0.5 text-[11px]">{STATUS_TEXT[rec.status]}</span>
        <SeverityBadge severity={rec.severity} />
        <LevelChip label="Impact" level={rec.impact} />
        <LevelChip label="Confidence" level={rec.confidence} />
        <span className="text-[11px] text-muted-foreground" title="Severity × impact × confidence weights">
          Priority {fmtNum(rec.priority, 2)}
        </span>
        <SimulatedChip simulated={rec.simulated} />
        <Link href={`/machines/${rec.machine_id}`} className="ml-auto font-mono text-xs text-muted-foreground hover:text-foreground">
          {rec.tag} · {rec.site_code}
        </Link>
      </div>
      <p className="mt-2 text-sm font-medium">{rec.title}</p>
      <p className="mt-1 text-xs">{rec.action}</p>
      <p className="mt-1 text-xs text-muted-foreground">{rec.rationale}</p>
      <p className="mt-1 text-[11px] text-muted-foreground">Evidence: {rec.impact_detail}</p>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
        <span>First detected {formatDate(rec.first_detected_at)}</span>
        <span>Last confirmed {formatDate(rec.last_detected_at)}</span>
        {rec.incident && (
          <Link href={`/incidents/${rec.incident.id}`} className="hover:text-foreground hover:underline">
            INC-{rec.incident.number} ({rec.incident.status})
          </Link>
        )}
        {rec.work_order && (
          <Link href={`/maintenance/${rec.work_order.id}`} className="hover:text-foreground hover:underline">
            WO-{rec.work_order.number} ({rec.work_order.status.replaceAll("_", " ")})
          </Link>
        )}
        {rec.decided_by && (
          <span>
            {STATUS_TEXT[rec.status]} by {rec.decided_by} · {formatDate(rec.decided_at)}
            {rec.status_note ? ` — “${rec.status_note}”` : ""}
          </span>
        )}
      </div>

      {allowed && choices.length > 0 && (
        <div className="mt-3 border-t border-border pt-3">
          {mode === null ? (
            <div className="flex flex-wrap gap-2">
              {choices.includes("accepted") && (
                <Button size="sm" onClick={() => setMode("accepted")}>
                  <ClipboardList aria-hidden />
                  Accept
                </Button>
              )}
              {choices.includes("completed") && (
                <Button size="sm" variant="outline" onClick={() => setMode("completed")}>
                  <CheckCircle2 aria-hidden />
                  Mark completed
                </Button>
              )}
              <Button size="sm" variant="ghost" onClick={() => setMode("rejected")}>
                <XCircle aria-hidden />
                Reject
              </Button>
            </div>
          ) : (
            <div className="space-y-2">
              <TextArea
                rows={2}
                placeholder={mode === "rejected" ? "Why is this not needed? (optional)" : "Note (optional)"}
                value={note}
                onChange={(e) => setNote(e.target.value)}
                maxLength={2000}
              />
              {mode === "accepted" && canCreateWo && !rec.work_order && (
                <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  <input type="checkbox" checked={withWorkOrder} onChange={(e) => setWithWorkOrder(e.target.checked)} />
                  Open a maintenance work order for this
                </label>
              )}
              <div className="flex gap-2">
                <Button size="sm" disabled={action.busy} onClick={() => void submit(mode)}>
                  {mode === "accepted" ? "Confirm accept" : mode === "completed" ? "Confirm completed" : "Confirm reject"}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setMode(null)}>
                  Cancel
                </Button>
              </div>
            </div>
          )}
          <ErrorNote error={action.error} />
        </div>
      )}
    </li>
  );
}

export function InsightsTab({
  report,
  siteId,
  machineId,
}: {
  report: InsightsReport;
  siteId?: string;
  machineId?: string;
}) {
  const { can, me } = useAuth();
  const [statusFilter, setStatusFilter] = useState<"open" | RecommendationStatus | "all">("open");
  const pageKey = `${statusFilter}|${siteId ?? ""}|${machineId ?? ""}`;
  const [paging, setPaging] = useState({ key: pageKey, offset: 0 });
  const offset = paging.key === pageKey ? paging.offset : 0;
  const setOffset = (o: number) => setPaging({ key: pageKey, offset: o });
  const [page, setPage] = useState<Page<Recommendation> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const gen = useAction();
  const [genResult, setGenResult] = useState<string | null>(null);
  const reload = useCallback(() => setTick((t) => t + 1), []);

  const statuses: RecommendationStatus[] | undefined =
    statusFilter === "open" ? ["new", "accepted"] : statusFilter === "all" ? undefined : [statusFilter];

  useEffect(() => {
    const controller = new AbortController();
    analyticsApi
      .recommendations({ status: statuses, site_id: siteId, machine_id: machineId, limit: PAGE, offset }, controller.signal)
      .then(
        (p) => {
          setPage(p);
          setError(null);
        },
        (e: unknown) => {
          if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Failed to load");
        },
      );
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- statuses derives from statusFilter
  }, [statusFilter, siteId, machineId, offset, tick]);

  const manageable = (me?.sites ?? []).some((s) => !s.archived && can("recommendations.manage", s.id));
  const skippedByRule = report.skipped.reduce<Record<string, number>>((acc, s) => {
    acc[s.rule] = (acc[s.rule] ?? 0) + 1;
    return acc;
  }, {});

  return (
    <div className="grid gap-5 xl:grid-cols-2">
      <section className="space-y-3">
        <div>
          <h2 className="text-sm font-semibold">Insights</h2>
          <p className="text-[11px] text-muted-foreground">
            The selected range compared with the {report.baseline_days} days before it. Each one says why it was flagged.
          </p>
        </div>
        {report.insights.length === 0 ? (
          <p className="rounded-lg border border-dashed border-border p-6 text-center text-xs text-muted-foreground">
            Nothing unusual against the baseline for the machines with enough data.
          </p>
        ) : (
          <ul className="space-y-3">
            {report.insights.map((ins) => (
              <InsightCard key={ins.key} ins={ins} />
            ))}
          </ul>
        )}
        <details className="rounded-lg border border-border bg-card/40 p-3 text-xs text-muted-foreground">
          <summary className="cursor-pointer font-medium">Coverage of the checks</summary>
          <ul className="mt-2 space-y-1">
            {Object.entries(KIND_LABEL).map(([rule, name]) => (
              <li key={rule} className="flex justify-between gap-2">
                <span>{name}</span>
                <span className="font-mono">
                  {report.checked[rule] ?? 0} checked · {skippedByRule[rule] ?? 0} without enough data
                </span>
              </li>
            ))}
          </ul>
          {report.skipped.length > 0 && (
            <ul className="mt-2 max-h-40 list-disc space-y-0.5 overflow-y-auto pl-5">
              {report.skipped.slice(0, 50).map((s) => (
                <li key={`${s.machine_id}:${s.rule}`}>
                  {s.tag}: {KIND_LABEL[s.rule] ?? s.rule} — {s.reason}
                </li>
              ))}
            </ul>
          )}
        </details>
      </section>

      <section className="space-y-3">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold">Recommendations</h2>
            <p className="text-[11px] text-muted-foreground">
              Generated from the last 7 days every 15 minutes. Evidence is measured; nothing here is a projected saving.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Recommendation status"
              className="h-7 rounded-md border border-input bg-background px-2 text-xs"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as typeof statusFilter)}
            >
              <option value="open">Open</option>
              {RECOMMENDATION_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {STATUS_TEXT[s]}
                </option>
              ))}
              <option value="all">All</option>
            </select>
            <CsvButton
              kind="recommendations"
              params={{ status: statuses, site_id: siteId, machine_id: machineId }}
            />
            {manageable && (
              <Button
                size="sm"
                variant="outline"
                disabled={gen.busy}
                onClick={async () => {
                  const r = await gen.run(() => analyticsApi.generate(siteId));
                  if (r) {
                    setGenResult(`${r.created} new · ${r.updated} refreshed · ${r.completed} completed`);
                    reload();
                  }
                }}
              >
                <RefreshCw aria-hidden className={gen.busy ? "animate-spin" : undefined} />
                Re-analyse now
              </Button>
            )}
          </div>
        </div>
        {genResult && <p className="text-[11px] text-muted-foreground">{genResult}</p>}
        <ErrorNote error={error ?? gen.error} />
        {page && page.items.length === 0 ? (
          <p className="rounded-lg border border-dashed border-border p-6 text-center text-xs text-muted-foreground">
            No {statusFilter === "all" ? "" : statusFilter === "open" ? "open " : `${STATUS_TEXT[statusFilter].toLowerCase()} `}
            recommendations for these filters.
          </p>
        ) : (
          <ul className="space-y-3">
            {page?.items.map((rec) => <RecommendationCard key={rec.id} rec={rec} onChanged={reload} />)}
          </ul>
        )}
        {page && <Pager total={page.total} limit={page.limit} offset={page.offset} onChange={setOffset} />}
      </section>
    </div>
  );
}
