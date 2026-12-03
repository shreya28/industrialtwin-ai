"use client";

import {
  AlertTriangle,
  CheckCircle2,
  ChevronRight,
  ClipboardPlus,
  Database,
  Info,
  Loader2,
  ShieldAlert,
  Wrench,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { AXIS_TICK, ChartCard, TooltipBox } from "@/components/analytics/shared";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { SERIES_COLORS, fmtNum } from "@/lib/analytics";
import {
  copilotApi,
  parseAnswer,
  safeLink,
  SOURCE_LABEL,
  TOOL_LABEL,
  type Block,
  type ChartSpec,
  type Message,
  type Source,
  type Span,
  type WorkOrderDraft,
} from "@/lib/copilot";
import { formatDate } from "@/lib/operations";
import { cn } from "@/lib/utils";

function Spans({ spans }: { spans: Span[] }) {
  return (
    <>
      {spans.map((s, i) =>
        s.code ? (
          <code key={i} className="rounded bg-secondary px-1 font-mono text-[0.85em]">
            {s.text}
          </code>
        ) : s.bold ? (
          <strong key={i} className="font-semibold">
            {s.text}
          </strong>
        ) : (
          <span key={i}>{s.text}</span>
        ),
      )}
    </>
  );
}

export function AnswerText({ text }: { text: string }) {
  const blocks: Block[] = parseAnswer(text);
  return (
    <div className="space-y-2 text-sm leading-relaxed">
      {blocks.map((b, i) => {
        if (b.kind === "heading")
          return (
            <p key={i} className="font-semibold">
              <Spans spans={b.spans} />
            </p>
          );
        if (b.kind === "list") {
          const Tag = b.ordered ? "ol" : "ul";
          return (
            <Tag key={i} className={cn("space-y-1 pl-5", b.ordered ? "list-decimal" : "list-disc")}>
              {b.items.map((item, j) => (
                <li key={j}>
                  <Spans spans={item} />
                </li>
              ))}
            </Tag>
          );
        }
        return (
          <p key={i}>
            <Spans spans={b.spans} />
          </p>
        );
      })}
    </div>
  );
}

export function ModeBadge({ mode, model }: { mode: Message["mode"]; model: string | null }) {
  if (mode === "model")
    return (
      <span
        className="rounded-md border border-border px-1.5 py-0.5 text-[10px] text-muted-foreground"
        title="The language model chose the records and wrote the answer"
      >
        AI answer{model ? ` · ${model}` : ""}
      </span>
    );
  if (mode === "grounded")
    return (
      <span
        className="rounded-md border border-border px-1.5 py-0.5 text-[10px] text-muted-foreground"
        title="Records matched by rules and listed without AI interpretation"
      >
        Records only
      </span>
    );
  return null;
}

export function Warnings({ warnings }: { warnings: string[] }) {
  if (!warnings.length) return null;
  return (
    <ul className="space-y-1">
      {warnings.map((w) => (
        <li key={w} className="flex gap-1.5 text-[11px] text-warning">
          <AlertTriangle className="mt-0.5 size-3 shrink-0" aria-hidden />
          <span>{w}</span>
        </li>
      ))}
    </ul>
  );
}

export function SourcesList({ sources }: { sources: Source[] }) {
  const [all, setAll] = useState(false);
  if (!sources.length) return null;
  const shown = all ? sources : sources.slice(0, 6);
  return (
    <div>
      <p className="mb-1 flex items-center gap-1 text-[11px] font-medium text-muted-foreground">
        <Database className="size-3" aria-hidden /> Sources ({sources.length})
      </p>
      <ul className="flex flex-wrap gap-1.5">
        {shown.map((s) => {
          const href = safeLink(s.link);
          const body = (
            <>
              <span className="text-muted-foreground">{SOURCE_LABEL[s.type] ?? s.type}</span>
              <span className="max-w-56 truncate">{s.label}</span>
              {s.at && <span className="text-muted-foreground">· {formatDate(s.at)}</span>}
            </>
          );
          const cls =
            "inline-flex max-w-full items-center gap-1 rounded-md border border-border bg-card/60 px-1.5 py-0.5 text-[11px]";
          return (
            <li key={`${s.type}:${s.id}`} className="max-w-full">
              {href ? (
                <Link href={href} className={cn(cls, "hover:border-accent hover:text-foreground")}>
                  {body}
                </Link>
              ) : (
                <span className={cls}>{body}</span>
              )}
            </li>
          );
        })}
        {sources.length > 6 && (
          <li>
            <button
              type="button"
              className="text-[11px] text-accent hover:underline"
              onClick={() => setAll((v) => !v)}
            >
              {all ? "Show fewer" : `Show all ${sources.length}`}
            </button>
          </li>
        )}
      </ul>
    </div>
  );
}

export function ToolCalls({ calls }: { calls: Message["tool_calls"] }) {
  if (!calls.length) return null;
  const failed = calls.filter((c) => !c.ok).length;
  return (
    <details className="group text-[11px] text-muted-foreground">
      <summary className="flex cursor-pointer list-none items-center gap-1 hover:text-foreground">
        <ChevronRight className="size-3 transition-transform group-open:rotate-90" aria-hidden />
        {calls.length} data request{calls.length === 1 ? "" : "s"}
        {failed > 0 && <span className="text-warning">· {failed} failed</span>}
      </summary>
      <ol className="mt-1 space-y-1 border-l border-border pl-3">
        {calls.map((c, i) => (
          <li key={i} className="flex flex-wrap items-baseline gap-x-1.5">
            {c.ok ? (
              <CheckCircle2 className="size-3 self-center text-chart-3" aria-hidden />
            ) : (
              <ShieldAlert className="size-3 self-center text-warning" aria-hidden />
            )}
            <span className="text-foreground/90">{TOOL_LABEL[c.name] ?? c.name}</span>
            <code className="font-mono text-[10px]">{JSON.stringify(c.input)}</code>
            <span>
              · {c.ok ? `${c.records} record${c.records === 1 ? "" : "s"}` : c.error} · {c.duration_ms} ms
            </span>
          </li>
        ))}
      </ol>
    </details>
  );
}

function chartLabel(spec: ChartSpec, x: string): string {
  if (spec.group_by !== "period") return x;
  const d = new Date(x);
  if (Number.isNaN(d.getTime())) return x;
  return spec.granularity === "hour"
    ? d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit" })
    : d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function ChartTip({
  active,
  payload,
  label,
  unit,
}: {
  active?: boolean;
  payload?: readonly { payload?: { label: string; value: number | null } }[];
  label: string;
  unit: string;
}) {
  const row = payload?.[0]?.payload;
  if (!active || !row) return null;
  return (
    <TooltipBox
      title={row.label}
      rows={[{ label, value: row.value === null ? "no data" : fmtNum(row.value, 2, unit) }]}
    />
  );
}

export function CopilotChart({ spec }: { spec: ChartSpec }) {
  const rows = spec.rows.map((r) => ({ ...r, label: chartLabel(spec, r.x) }));
  const unit = spec.unit ? ` ${spec.unit}` : "";
  const hasData = rows.some((r) => r.value !== null);
  const color = SERIES_COLORS[0];
  return (
    <ChartCard
      title={`${spec.label}${unit ? ` (${spec.unit})` : ""} by ${spec.group_by}`}
      subtitle={
        <>
          From the analytics endpoints · {spec.granularity} periods in {spec.timezone}
          {spec.data_source && spec.data_source !== "real" ? ` · data source: ${spec.data_source}` : ""}
          {safeLink(spec.link) && (
            <>
              {" · "}
              <Link href={safeLink(spec.link)!} className="text-accent hover:underline">
                Open in Analytics
              </Link>
            </>
          )}
        </>
      }
    >
      {hasData ? (
        <div className="h-52 w-full">
          <ResponsiveContainer width="100%" height="100%">
            {spec.kind === "line" ? (
              <LineChart data={rows} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--border)" />
                <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={{ stroke: "var(--border)" }} minTickGap={16} />
                <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} width={44} />
                <Tooltip content={<ChartTip label={spec.label} unit={unit} />} isAnimationActive={false} />
                <Line dataKey="value" stroke={color} strokeWidth={2} dot={rows.length < 30 ? { r: 3 } : false} connectNulls={false} isAnimationActive={false} />
              </LineChart>
            ) : (
              <BarChart data={rows} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--border)" />
                <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={{ stroke: "var(--border)" }} minTickGap={8} />
                <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} width={44} />
                <Tooltip content={<ChartTip label={spec.label} unit={unit} />} cursor={{ fill: "var(--secondary)", opacity: 0.4 }} isAnimationActive={false} />
                <Bar dataKey="value" fill={color} radius={[4, 4, 0, 0]} maxBarSize={48} isAnimationActive={false} />
              </BarChart>
            )}
          </ResponsiveContainer>
        </div>
      ) : (
        <p className="py-6 text-center text-xs text-muted-foreground">No data in this range.</p>
      )}
      <details className="mt-2 text-[11px] text-muted-foreground">
        <summary className="cursor-pointer hover:text-foreground">Table</summary>
        <table className="mt-1 w-full text-left">
          <thead>
            <tr>
              <th className="py-0.5 font-medium">{spec.group_by}</th>
              <th className="py-0.5 text-right font-medium">
                {spec.label}
                {unit}
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.x} className="border-t border-border/60">
                <td className="py-0.5">{r.label}</td>
                <td className="py-0.5 text-right font-mono tabular-nums">
                  {r.value === null ? "—" : fmtNum(r.value, 2)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </ChartCard>
  );
}

/** A work-order draft from the copilot. Nothing exists until the user confirms here; the
 * work order is then created through the normal endpoint, which checks the role again. */
export function WorkOrderDraftCard({ draft }: { draft: WorkOrderDraft }) {
  const [state, setState] = useState<"idle" | "confirming" | "saving" | "done" | "error">("idle");
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<{ id: string; number: number } | null>(null);
  const b = draft.body;

  async function confirm() {
    setState("saving");
    setError(null);
    try {
      setCreated(await copilotApi.createWorkOrder(b));
      setState("done");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create the work order");
      setState("error");
    }
  }

  return (
    <div className="rounded-lg border border-accent/40 bg-accent/5 p-3 text-xs">
      <p className="flex items-center gap-1.5 font-medium">
        <ClipboardPlus className="size-3.5 text-accent" aria-hidden />
        Draft work order for {draft.machine_tag} — not created yet
      </p>
      <dl className="mt-2 grid gap-x-3 gap-y-1 sm:grid-cols-[auto_1fr]">
        <dt className="text-muted-foreground">Title</dt>
        <dd>{b.title}</dd>
        <dt className="text-muted-foreground">Issue</dt>
        <dd className="whitespace-pre-line">{b.issue}</dd>
        <dt className="text-muted-foreground">Action</dt>
        <dd className="whitespace-pre-line">{b.recommended_action}</dd>
        <dt className="text-muted-foreground">Priority</dt>
        <dd className="capitalize">{b.priority}</dd>
        {b.due_at && (
          <>
            <dt className="text-muted-foreground">Due</dt>
            <dd>{formatDate(b.due_at)}</dd>
          </>
        )}
      </dl>
      {draft.existing_open.length > 0 && (
        <p className="mt-2 flex gap-1.5 text-warning">
          <Info className="mt-0.5 size-3 shrink-0" aria-hidden />
          <span>
            Already open on this machine:{" "}
            {draft.existing_open.map((w, i) => (
              <span key={w.id}>
                {i > 0 && ", "}
                <Link href={`/maintenance/${w.id}`} className="font-mono underline">
                  {w.ref}
                </Link>{" "}
                ({w.status})
              </span>
            ))}
            . Check these before creating another.
          </span>
        </p>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {!draft.allowed ? (
          <p className="text-muted-foreground">Your role cannot create work orders on this site.</p>
        ) : state === "done" && created ? (
          <p className="flex items-center gap-1.5 text-chart-3">
            <CheckCircle2 className="size-3.5" aria-hidden /> Created{" "}
            <Link href={`/maintenance/${created.id}`} className="font-mono underline">
              WO-{created.number}
            </Link>
          </p>
        ) : state === "confirming" || state === "saving" ? (
          <>
            <span>Create this work order?</span>
            <Button size="sm" onClick={confirm} disabled={state === "saving"}>
              {state === "saving" ? <Loader2 className="animate-spin" aria-hidden /> : <Wrench aria-hidden />}
              Confirm and create
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setState("idle")} disabled={state === "saving"}>
              Cancel
            </Button>
          </>
        ) : (
          <Button size="sm" variant="outline" onClick={() => setState("confirming")}>
            <ClipboardPlus aria-hidden /> Review and create…
          </Button>
        )}
        {error && <span className="text-destructive">{error}</span>}
      </div>
    </div>
  );
}

export function AssistantMessage({ message, onRetry }: { message: Message; onRetry?: () => void }) {
  if (message.withheld)
    return (
      <p className="flex items-center gap-1.5 text-xs italic text-muted-foreground">
        <ShieldAlert className="size-3.5" aria-hidden /> {message.content}
      </p>
    );
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <ModeBadge mode={message.mode} model={message.model} />
        <span className="text-[10px] text-muted-foreground">{formatDate(message.created_at)}</span>
      </div>
      {message.mode === "error" ? (
        <div className="flex flex-wrap items-center gap-2 text-sm text-destructive">
          <AlertTriangle className="size-4" aria-hidden /> {message.content}
          {onRetry && (
            <Button size="sm" variant="outline" onClick={onRetry}>
              Try again
            </Button>
          )}
        </div>
      ) : (
        <AnswerText text={message.content} />
      )}
      <Warnings warnings={message.warnings} />
      {message.chart && <CopilotChart spec={message.chart} />}
      {message.actions.map((a, i) => (
        <WorkOrderDraftCard key={i} draft={a} />
      ))}
      <SourcesList sources={message.sources} />
      <ToolCalls calls={message.tool_calls} />
    </div>
  );
}
