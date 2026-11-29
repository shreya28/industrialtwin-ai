import { FlaskConical } from "lucide-react";

import type { ModelInfo, TaskEvaluation } from "@/lib/api";

const TASKS: { key: string; title: string; unit: string }[] = [
  { key: "forecast_temperature", title: "Temperature forecast (15–60 min)", unit: "°C" },
  { key: "forecast_vibration", title: "Vibration forecast (15–60 min)", unit: "mm/s" },
  { key: "degradation", title: "Degradation estimate", unit: "0–1" },
  { key: "rul", title: "Remaining useful life", unit: "h" },
  { key: "failure_risk", title: "Failure within 24 h", unit: "" },
];

const MODEL_LABEL: Record<string, string> = {
  random_forest: "Random Forest",
  xgboost: "XGBoost",
  gradient_boosting: "Gradient Boosting",
  baseline_mean: "Baseline: mean",
  baseline_ridge: "Baseline: linear (ridge)",
  baseline_persistence: "Baseline: no change",
  baseline_prior: "Baseline: base rate",
  baseline_logistic: "Baseline: logistic",
};

const n = (v: number | null | undefined, digits = 3) =>
  v === null || v === undefined ? "—" : Number(v.toPrecision(digits)).toString();

function TaskTable({ task, unit }: { task: TaskEvaluation; unit: string }) {
  const rows = Object.entries(task.test).filter(([name]) => name !== "selected");
  const classification = task.kind === "classification";
  const head = classification
    ? ["Precision", "Recall", "F1", "ROC-AUC"]
    : [`MAE${unit ? ` (${unit})` : ""}`, "RMSE", "R²"];
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[420px] text-xs">
        <thead>
          <tr className="border-b border-border text-left text-muted-foreground">
            <th className="py-1.5 pr-3 font-medium">Model</th>
            {head.map((h) => (
              <th key={h} className="py-1.5 pr-3 text-right font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="font-mono tabular-nums">
          {rows.map(([name, m]) => {
            const selected = name === task.selected;
            const cells = classification
              ? [m.precision, m.recall, m.f1, m.roc_auc]
              : [m.mae, m.rmse, m.r2];
            return (
              <tr
                key={name}
                className={
                  selected ? "border-b border-border/60 bg-accent/10" : "border-b border-border/60"
                }
              >
                <td className="py-1.5 pr-3 font-sans">
                  {MODEL_LABEL[name] ?? name}
                  {selected && <span className="ml-1.5 text-[10px] text-accent">selected</span>}
                </td>
                {cells.map((c, i) => (
                  <td key={i} className="py-1.5 pr-3 text-right">
                    {n(c ?? null)}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function RiskNote({ task }: { task: TaskEvaluation }) {
  const ew = task.early_warning;
  const pct = (v: number | null | undefined) =>
    v === null || v === undefined ? "—" : `${Math.round(v * 100)}%`;
  return (
    <p className="text-[11px] text-muted-foreground">
      &ldquo;High&rdquo; at score ≥ {n(task.threshold, 4)} (chosen by cross-validation grouped by
      machine life).
      {ew && (
        <>
          {" "}
          &ldquo;Elevated&rdquo; at ≥ {n(ew.threshold, 4)}
          {ew.max_false_positive_rate !== undefined &&
            `, the lowest score that flagged at most ${pct(ew.max_false_positive_rate)} of non-failing periods in cross-validation`}
          . On the test lives it caught {pct(ew.test.recall)} of failures with precision{" "}
          {pct(ew.test.precision)}.
        </>
      )}{" "}
      Scores rank risk; they are not calibrated probabilities.
    </p>
  );
}

/** Held-out test metrics for every candidate and baseline, with what they do and don't show. */
export function ModelPerformance({ info }: { info: ModelInfo }) {
  const meta = info.metadata;
  if (!info.available || !meta) {
    return (
      <p className="text-sm text-muted-foreground">
        No trained model is loaded{info.detail ? `: ${info.detail}` : "."} Train one with{" "}
        <code className="font-mono text-xs">python -m industrialtwin_ml.train</code> (see{" "}
        <code className="font-mono text-xs">ml/README.md</code>).
      </p>
    );
  }
  const ds = meta.dataset;
  return (
    <div className="space-y-4">
      <div className="flex gap-2 rounded-md border border-[#fab219]/40 bg-[#fab219]/10 p-3 text-xs">
        <FlaskConical className="mt-0.5 size-4 shrink-0 text-[#fab219]" aria-hidden />
        <p>
          <span className="font-semibold">Synthetic-data evaluation. </span>
          {info.evaluation_note}
        </p>
      </div>
      <p className="text-xs text-muted-foreground">
        Bundle <span className="font-mono">{info.version}</span> · {ds.machines} machines,{" "}
        {ds.readings.toLocaleString()} readings, {ds.lives_total} machine lives (train{" "}
        {ds.train.lives} / validation {ds.validation.lives} / test {ds.test.lives}, split by time
        and by whole life). Metrics below are on the {ds.test.lives} test lives, never seen in
        training or model selection.
      </p>
      <div className="grid gap-4 xl:grid-cols-2">
        {TASKS.filter((t) => meta.tasks[t.key]).map((t) => (
          <section key={t.key} className="space-y-1.5">
            <h3 className="text-sm font-medium">{t.title}</h3>
            <TaskTable task={meta.tasks[t.key]} unit={t.unit} />
            {t.key === "failure_risk" && <RiskNote task={meta.tasks[t.key]} />}
          </section>
        ))}
      </div>
    </div>
  );
}
