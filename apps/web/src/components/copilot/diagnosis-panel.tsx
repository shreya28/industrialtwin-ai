"use client";

import { AlertTriangle, Bot, Loader2, Stethoscope } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { AnswerText, SourcesList } from "@/components/copilot/answer";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { copilotApi, copilotHref, safeLink, type Diagnosis } from "@/lib/copilot";
import { formatDate } from "@/lib/operations";
import { cn } from "@/lib/utils";

const COVERAGE_TEXT = {
  high: "Recent readings, a recent prediction and an anomaly assessment",
  medium: "Some evidence is missing or old",
  low: "Little recent evidence",
} as const;

/** Explainable diagnosis of one machine, run on request: measured facts, model predictions
 * and (when a model is configured) an AI interpretation, kept visibly apart. */
export function DiagnosisPanel({ machineId }: { machineId: string }) {
  const [diagnosis, setDiagnosis] = useState<Diagnosis | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setLoading(true);
    setError(null);
    try {
      setDiagnosis(await copilotApi.diagnose(machineId));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Diagnosis failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <section aria-label="Diagnosis" className="space-y-3 rounded-lg border border-border bg-card/60 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Stethoscope className="size-4 text-accent" aria-hidden />
        <h3 className="text-sm font-semibold">Explainable diagnosis</h3>
        <span className="text-[11px] text-muted-foreground">
          Combines readings, trends, anomalies and predictions from the last 24 h
        </span>
        <div className="ml-auto flex gap-2">
          <Button size="sm" variant="outline" asChild>
            <Link href={copilotHref({ machine_id: machineId, page: "machine" })}>
              <Bot aria-hidden /> Ask Copilot
            </Link>
          </Button>
          <Button size="sm" onClick={run} disabled={loading}>
            {loading ? <Loader2 className="animate-spin" aria-hidden /> : <Stethoscope aria-hidden />}
            {diagnosis ? "Run again" : "Diagnose"}
          </Button>
        </div>
      </div>
      {error && (
        <p className="flex items-center gap-1.5 text-xs text-destructive">
          <AlertTriangle className="size-3.5" aria-hidden /> {error}
        </p>
      )}
      {diagnosis && (
        <div className="grid gap-4 lg:grid-cols-3">
          <div className="space-y-2">
            <h4 className="text-xs font-semibold">Measured facts</h4>
            {diagnosis.facts.length === 0 ? (
              <p className="text-xs text-muted-foreground">Nothing abnormal in the readings, state or alerts.</p>
            ) : (
              <ul className="space-y-1.5 text-xs">
                {diagnosis.facts.map((f, i) => (
                  <li
                    key={i}
                    className={cn(
                      "border-l-2 pl-2",
                      f.level === "alarm" ? "border-destructive" : f.level === "warning" ? "border-warning" : "border-border",
                    )}
                  >
                    <p>{f.statement}</p>
                    <p className="text-[10px] text-muted-foreground">
                      {safeLink(f.link) ? (
                        <Link href={safeLink(f.link)!} className="hover:underline">
                          {f.source}
                        </Link>
                      ) : (
                        f.source
                      )}
                      {f.at ? ` · ${formatDate(f.at)}` : ""}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="space-y-2">
            <h4 className="text-xs font-semibold">Model predictions</h4>
            {diagnosis.predictions.length === 0 ? (
              <p className="text-xs text-muted-foreground">No model output available.</p>
            ) : (
              <ul className="space-y-1.5 text-xs">
                {diagnosis.predictions.map((p, i) => (
                  <li key={i} className="border-l-2 border-chart-1 pl-2">
                    <p>{p.statement}</p>
                    <p className="text-[10px] text-muted-foreground">
                      {[
                        p.model_version && `model ${p.model_version}`,
                        p.confidence && `confidence ${p.confidence}`,
                        p.data_completeness !== null && `data ${Math.round(p.data_completeness * 100)}% complete`,
                        p.at && formatDate(p.at),
                        p.stale && "stale",
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </p>
                  </li>
                ))}
              </ul>
            )}
            {diagnosis.unavailable.length > 0 && (
              <>
                <h4 className="pt-1 text-xs font-semibold">Not available</h4>
                <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-muted-foreground">
                  {diagnosis.unavailable.map((u) => (
                    <li key={u}>{u}</li>
                  ))}
                </ul>
              </>
            )}
          </div>
          <div className="space-y-2">
            <h4 className="text-xs font-semibold">Interpretation</h4>
            {diagnosis.interpretation ? (
              <div className="rounded-md border border-dashed border-accent/50 p-2">
                <AnswerText text={diagnosis.interpretation} />
              </div>
            ) : null}
            <p className="text-[11px] text-muted-foreground">{diagnosis.interpretation_note}</p>
            <p className="text-[11px]">
              <span className="font-medium">Evidence coverage: {diagnosis.evidence_coverage}</span>{" "}
              <span className="text-muted-foreground">
                — {COVERAGE_TEXT[diagnosis.evidence_coverage]}
                {diagnosis.coverage_reasons.length ? ` (${diagnosis.coverage_reasons.join("; ")})` : ""}. This
                describes the evidence, not the probability of a fault.
              </span>
            </p>
          </div>
          <div className="lg:col-span-3">
            <SourcesList sources={diagnosis.sources} />
          </div>
        </div>
      )}
    </section>
  );
}
