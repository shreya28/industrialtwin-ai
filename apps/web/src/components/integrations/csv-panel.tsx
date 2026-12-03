"use client";

import { Download, FileUp } from "lucide-react";
import { useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { ErrorNote, Field, Select, TextArea, useAction } from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { Section } from "@/components/integrations/common";
import {
  downloadCsv,
  EXPORT_DATASETS,
  exportUrl,
  ImportRefused,
  integrationsApi,
  type ExportDataset,
  type ImportKind,
  type ImportPlan,
} from "@/lib/integrations";
import { cn } from "@/lib/utils";

const ACTION_TEXT = {
  create: "Will be created",
  unchanged: "Already exists, identical",
  conflict: "Already exists with different values (left unchanged)",
  error: "Error",
} as const;

function PlanTable({ plan }: { plan: ImportPlan }) {
  return (
    <div className="space-y-2">
      <p className="text-xs">
        {plan.counts.create} to create · {plan.counts.unchanged} unchanged · {plan.counts.conflict} conflicts ·{" "}
        <span className={cn(plan.counts.error > 0 && "font-medium text-destructive")}>{plan.counts.error} errors</span>
      </p>
      <div className="max-h-96 overflow-auto rounded-md border border-border">
        <table className="w-full text-left text-[11px]">
          <thead className="sticky top-0 bg-card text-muted-foreground">
            <tr>
              <th className="px-2 py-1 font-medium">Line</th>
              <th className="px-2 py-1 font-medium">Row</th>
              <th className="px-2 py-1 font-medium">Result</th>
            </tr>
          </thead>
          <tbody>
            {plan.rows.map((r) => (
              <tr key={r.line} className="border-t border-border/60 align-top">
                <td className="px-2 py-1 font-mono">{r.line}</td>
                <td className="px-2 py-1 font-mono">{r.key}</td>
                <td className="px-2 py-1">
                  <span
                    className={cn(
                      r.action === "error" && "text-destructive",
                      r.action === "conflict" && "text-warning",
                      r.action === "create" && "text-success",
                    )}
                  >
                    {ACTION_TEXT[r.action]}
                  </span>
                  {[...r.errors, ...r.differences].map((m, n) => (
                    <span key={n} className="block text-muted-foreground">
                      {m}
                    </span>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function ImportSection({ canImport }: { canImport: boolean }) {
  const [kind, setKind] = useState<ImportKind>("machines");
  const [text, setText] = useState("");
  const [plan, setPlan] = useState<ImportPlan | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const action = useAction();
  const reset = () => {
    setPlan(null);
    setDone(null);
  };

  return (
    <Section
      title="Import machines and sensors"
      description="Creates new rows only. Existing machines and sensors are never changed or deleted. Preview first; the import is refused while any row has an error."
    >
      {!canImport ? (
        <p className="text-xs text-muted-foreground">Importing needs permission to configure machines.</p>
      ) : (
        <div className="space-y-3 text-xs">
          <div className="flex flex-wrap items-end gap-3">
            <Field label="What">
              <Select
                value={kind}
                onChange={(e) => {
                  setKind(e.target.value as ImportKind);
                  reset();
                }}
              >
                <option value="machines">Machines</option>
                <option value="sensors">Sensors</option>
              </Select>
            </Field>
            <Button
              size="sm"
              variant="outline"
              onClick={() => void action.run(() => downloadCsv(integrationsApi.csv.templateUrl(kind), `${kind}-template.csv`))}
            >
              <Download aria-hidden /> Template
            </Button>
            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-border px-2.5 py-1.5 hover:bg-muted">
              <FileUp className="size-3.5" aria-hidden /> Choose CSV file
              <input
                type="file"
                accept=".csv,text/csv"
                className="sr-only"
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  if (!file) return;
                  if (file.size > 1_000_000) {
                    action.clear();
                    setText("");
                    void action.run(() => Promise.reject(new Error("The file is larger than 1 MB")));
                    return;
                  }
                  setText(await file.text());
                  reset();
                }}
              />
            </label>
          </div>
          <Field label="CSV content">
            <TextArea
              className="min-h-32 font-mono text-[11px]"
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                reset();
              }}
              spellCheck={false}
            />
          </Field>
          <div className="flex gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={action.busy || !text.trim()}
              onClick={async () => {
                reset();
                const p = await action.run(() => integrationsApi.csv.preview(kind, text));
                if (p) setPlan(p);
              }}
            >
              Preview
            </Button>
            <Button
              size="sm"
              disabled={action.busy || !plan || plan.counts.error > 0 || plan.counts.create === 0}
              onClick={async () => {
                try {
                  const r = await action.run(async () => {
                    try {
                      return await integrationsApi.csv.commit(kind, text);
                    } catch (err) {
                      if (err instanceof ImportRefused) setPlan(err.plan);
                      throw err;
                    }
                  });
                  if (r) {
                    setPlan(r);
                    setDone(`Created ${r.created ?? 0} ${kind}.`);
                  }
                } catch {
                  // shown by useAction
                }
              }}
            >
              Import {plan ? plan.counts.create : ""} new
            </Button>
          </div>
          <ErrorNote error={action.error} />
          {done && <p className="text-success">{done}</p>}
          {plan && <PlanTable plan={plan} />}
        </div>
      )}
    </Section>
  );
}

const DATASET_LABEL: Record<ExportDataset, string> = {
  machines: "Machines (re-importable)",
  sensors: "Sensors and limits (re-importable)",
  alerts: "Alerts",
  incidents: "Incidents",
  work_orders: "Work orders",
  environment: "Weather observations",
};

function ExportSection() {
  const { me, siteId } = useAuth();
  const action = useAction();
  const site = me?.sites.find((s) => s.id === siteId);
  return (
    <Section
      title="Export"
      description={`CSV of ${site ? `site ${site.code}` : "all your sites"} (follows the site selector in the header).`}
    >
      <ul className="space-y-1.5 text-xs">
        {EXPORT_DATASETS.map((d) => (
          <li key={d} className="flex items-center gap-2">
            <span className="flex-1">{DATASET_LABEL[d]}</span>
            <Button
              size="xs"
              variant="outline"
              disabled={action.busy}
              onClick={() => void action.run(() => downloadCsv(exportUrl(d, siteId), `${d}.csv`))}
            >
              <Download aria-hidden /> CSV
            </Button>
          </li>
        ))}
      </ul>
      <ErrorNote error={action.error} />
    </Section>
  );
}

export function CsvPanel({ canImport }: { canImport: boolean }) {
  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_20rem]">
      <ImportSection canImport={canImport} />
      <ExportSection />
    </div>
  );
}
