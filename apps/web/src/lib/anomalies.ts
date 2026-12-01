import type {
  AnomalyAssessment,
  AnomalySeverity,
  AnomalyStatus,
} from "@/lib/api";

/**
 * Anomaly status and severity use the reserved status palette (good / warning / serious /
 * critical) and are always shown with an icon and a label, never colour alone.
 */
export const STATUS_META: Record<
  AnomalyStatus,
  { label: string; color: string; help: string }
> = {
  known_operating: {
    label: "Normal operation",
    color: "#0ca30c",
    help: "behaviour matches normal operation at this load",
  },
  known_fault: {
    label: "Known fault pattern",
    color: "#fab219",
    help: "unusual, and resembles a fault seen in training",
  },
  uncertain: {
    label: "Uncertain",
    color: "#ec835a",
    help: "too little data, or outside the prediction models' training data",
  },
  unseen_pattern: {
    label: "Unseen pattern",
    color: "#d03b3b",
    help: "unusual and unlike any fault seen in training: investigate",
  },
};

export const SEVERITY_META: Record<
  AnomalySeverity,
  { label: string; color: string }
> = {
  normal: { label: "Normal", color: "#0ca30c" },
  warning: { label: "Warning", color: "#ec835a" },
  critical: { label: "Critical", color: "#d03b3b" },
};

export const CATEGORY_LABEL: Record<string, string> = {
  none: "—",
  vibration: "Abnormal vibration",
  thermal: "Unexpected thermal behaviour",
  pressure: "Pressure irregularity",
  power: "Unusual power consumption",
  mechanical_electrical: "Combined mechanical + electrical",
  rapid_transient: "Rapid transient (within a minute)",
  data_quality: "Data quality",
};

export const SENSOR_LABEL: Record<string, string> = {
  temperature_c: "Temperature",
  vibration_mm_s: "Vibration",
  pressure_bar: "Pressure",
  current_a: "Current",
  power_kw: "Power",
};

export const DRIFT_KIND_LABEL: Record<string, string> = {
  feature_drift: "Feature distribution drift",
  operating_profile: "Operating profile change",
  sensor_behaviour: "Sensor behaviour change",
  prediction_error: "Prediction error drift",
  concept_drift: "Concept drift (simulation only)",
};

const STATUS_RANK: Record<AnomalyStatus, number> = {
  unseen_pattern: 3,
  uncertain: 2,
  known_fault: 1,
  known_operating: 0,
};
const SEVERITY_RANK: Record<AnomalySeverity, number> = {
  critical: 2,
  warning: 1,
  normal: 0,
};

/** Most attention-worthy first: alerts, then severity, then status; missing last. */
export function byAttention(
  a: AnomalyAssessment | undefined,
  b: AnomalyAssessment | undefined,
): number {
  if (!a || !b) return a ? -1 : b ? 1 : 0;
  return (
    Number(b.alert) - Number(a.alert) ||
    SEVERITY_RANK[b.severity] - SEVERITY_RANK[a.severity] ||
    STATUS_RANK[b.status] - STATUS_RANK[a.status]
  );
}

/** Keep the newest assessment per machine id. */
export function mergeAssessments(
  current: Record<string, AnomalyAssessment>,
  incoming: AnomalyAssessment[],
): Record<string, AnomalyAssessment> {
  let next = current;
  for (const a of incoming) {
    const prev = next[a.machine_id];
    if (prev && Date.parse(prev.assessed_at) > Date.parse(a.assessed_at))
      continue;
    if (next === current) next = { ...current };
    next[a.machine_id] = a;
  }
  return next;
}

/** "Vibration 51% · Temperature 19%" — the top contributors, as shares. */
export function contributionText(
  contributions: { sensor: string; share: number }[],
  top = 2,
): string {
  return contributions
    .slice(0, top)
    .map(
      (c) =>
        `${SENSOR_LABEL[c.sensor] ?? c.sensor} ${Math.round(c.share * 100)}%`,
    )
    .join(" · ");
}
