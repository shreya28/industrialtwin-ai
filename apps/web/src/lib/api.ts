import { config } from "@/lib/config";

// Types mirror the API's Pydantic schemas (services/api/app/schemas/*).

export type DependencyStatus = {
  name: string;
  status: "ok" | "unavailable" | "disabled";
  latency_ms: number | null;
  detail: string | null;
};

export type HealthResponse = {
  status: "ok" | "degraded";
  service: string;
  version: string;
  environment: string;
  dependencies: DependencyStatus[];
};

export const MACHINE_STATES = ["normal", "degraded", "warning", "critical", "offline"] as const;
export type MachineState = (typeof MACHINE_STATES)[number];

export const MACHINE_TYPES = ["pump", "motor", "compressor", "fan", "gearbox"] as const;
export type MachineType = (typeof MACHINE_TYPES)[number];

export const METRIC_KEYS = [
  "temperature_c",
  "vibration_mm_s",
  "pressure_bar",
  "current_a",
  "power_kw",
  "rpm",
  "utilization_pct",
] as const;
export type MetricKey = (typeof METRIC_KEYS)[number];
export type Metrics = Record<MetricKey, number | null>;

export type Limit = {
  warn_low: number | null;
  alarm_low: number | null;
  warn_high: number | null;
  alarm_high: number | null;
};

export type MachineSummary = {
  id: string;
  machine_id: string;
  factory_id: string;
  name: string;
  machine_type: MachineType;
  lifecycle_status: string;
  state: MachineState;
  reasons: string[];
  state_since: string | null;
  last_reading_at: string | null;
  latest: { time: string; metrics: Metrics; sim_health?: number | null } | null;
};

export type MachineDetail = MachineSummary & {
  manufacturer: string | null;
  model: string | null;
  rated_power_kw: number | null;
  rated_speed_rpm: number | null;
  limits: Partial<Record<MetricKey, Limit>>;
};

/** Rule-based events derived from stored readings (not ML anomaly detection). */
export type MachineEvent = {
  time: string;
  kind: "state_change" | "offline";
  from_state: MachineState | null;
  to_state: MachineState | null;
  duration_s: number | null;
};

export type ReadingPoint = Metrics & { time: string; state: MachineState | null };

export type ReadingSeries = {
  id: string;
  machine_id: string;
  start: string;
  end: string;
  bucket_s: number | null;
  count: number;
  truncated: boolean;
  readings: ReadingPoint[];
};

export type Page<T> = { items: T[]; total: number; limit: number; offset: number };

export type DashboardOverview = {
  generated_at: string;
  total_machines: number;
  operational_machines: number;
  warning_machines: number;
  critical_machines: number;
  states: Record<MachineState, number>;
  average_temperature_c: number | null;
  total_power_kw: number | null;
  ingest: {
    mqtt_connected: boolean;
    received: number;
    stored: number;
    duplicates: number;
    rejected_invalid: number;
    rejected_unknown_machine: number;
    dropped: number;
    last_message_at: string | null;
    websocket_clients: number;
  };
  simulator: { online: boolean; running: boolean } | null;
};

export const SCENARIOS = [
  "overheating",
  "bearing_wear",
  "pressure_drop",
  "power_surge",
  "comm_failure",
  "degradation",
  "sensor_disconnect",
] as const;
export type Scenario = (typeof SCENARIOS)[number];

export type SimulatorMachine = {
  machine_id: string;
  name: string;
  machine_type: string;
  enabled: boolean;
  health: number;
  scenario: Scenario | null;
  scenario_progress: number;
};

export type SimulatorStatus = {
  online: boolean;
  factory_id: string;
  running: boolean;
  publish_interval_s: number;
  time_scale: number;
  messages_published: number;
  started_at: string | null;
  updated_at: string;
  machines: SimulatorMachine[];
  last_command: { command_id: string; ok: boolean; error: string | null } | null;
};

export type SimulatorStatusOut = {
  mqtt_connected: boolean;
  received_at: string | null;
  status: SimulatorStatus | null;
};

// --- Predictive maintenance (services/api/app/schemas/prediction.py) -------------------

export type RiskLevel = "low" | "elevated" | "high";
export type Confidence = "high" | "medium" | "low";

export type ForecastPoint = {
  horizon_min: number;
  at: string;
  value: number;
  /** ~10th / 90th percentile band from validation residuals. */
  low: number;
  high: number;
};

export type Prediction = {
  id: string;
  machine_id: string;
  machine_tag: string | null;
  created_at: string;
  window_end: string;
  model_version: string;
  degradation: number;
  failure_risk: number;
  failure_risk_level: RiskLevel;
  rul_hours: number | null;
  rul_capped: boolean;
  confidence: Confidence;
  data_completeness: number;
  temperature_forecast: ForecastPoint[];
  vibration_forecast: ForecastPoint[];
};

export type HealthStatus = "healthy" | "watch" | "maintenance_soon" | "maintenance_now";

export type HealthAssessment = {
  machine_id: string;
  machine_tag: string;
  health_score: number;
  status: HealthStatus;
  summary: string;
  prediction: Prediction;
  stale: boolean;
};

export type RegressionMetrics = { mae: number; rmse: number; r2: number; n: number };
export type ClassificationMetrics = {
  precision: number;
  recall: number;
  f1: number;
  roc_auc: number | null;
  pr_auc: number | null;
  false_positive_rate: number | null;
  threshold: number;
  positive_rate: number;
  n: number;
};
export type TaskEvaluation = {
  kind: "regression" | "classification";
  selected: string;
  threshold: number | null;
  interval: [number, number] | null;
  validation: Record<string, Partial<RegressionMetrics & ClassificationMetrics>>;
  /** Failure risk only: the "elevated" level and how it performs. */
  early_warning?: {
    threshold: number;
    max_false_positive_rate: number;
    cv: ClassificationMetrics;
    test: ClassificationMetrics;
  } | null;
  test: Record<string, Partial<RegressionMetrics & ClassificationMetrics> & { algorithm?: string }>;
};
export type DatasetPart = { lives: number; failed_lives: number; minutes: number };
export type ModelInfo = {
  available: boolean;
  version: string | null;
  detail: string | null;
  evaluation_note: string;
  metadata: {
    created_at: string;
    seed: number;
    stride_min: number;
    config: {
      failure_health: number;
      risk_horizon_h: number;
      rul_cap_h: number;
      forecast_horizons_min: number[];
    };
    dataset: {
      source: string;
      machines: number;
      readings: number;
      time_range: [string, string];
      lives_total: number;
      train: DatasetPart;
      validation: DatasetPart;
      test: DatasetPart;
    };
    libraries: Record<string, string>;
    tasks: Record<string, TaskEvaluation>;
  } | null;
};

// --- Anomaly intelligence (services/api/app/schemas/intelligence.py) ------------------

export type AnomalySeverity = "normal" | "warning" | "critical";
export type AnomalyStatus = "known_operating" | "known_fault" | "unseen_pattern" | "uncertain";
export type SensorContribution = { sensor: string; share: number };

export type AnomalyAssessment = {
  machine_id: string;
  machine_tag: string;
  assessed_at: string;
  model_version: string;
  window_end: string;
  severity: AnomalySeverity;
  status: AnomalyStatus;
  category: string;
  alert: boolean;
  reasons: string[];
  votes: Record<string, number>;
  scores: Record<string, { score: number; warning: number; critical: number }>;
  contributions: SensorContribution[];
  residuals: Record<string, number>;
  guard: { outside: boolean; detectors: Record<string, { score: number; threshold: number }> } | null;
  novelty: { distance: number; threshold: number; nearest_known: string } | null;
  data_completeness: number;
  /** High-frequency path (within-minute ranges); inactive without high-frequency data. */
  fast_path?: {
    active: boolean;
    flagged?: boolean;
    severity?: AnomalySeverity;
    reason?: string;
    sensors?: { sensor: string; range: number; threshold: number; ratio: number; minute: string }[];
  } | null;
};

export type AnomalyEpisode = {
  id: string;
  machine_id: string;
  machine_tag: string | null;
  started_at: string;
  last_seen_at: string;
  ended_at: string | null;
  severity: AnomalySeverity;
  status: AnomalyStatus;
  category: string;
  alert: boolean;
  assessments: number;
  model_version: string;
  scores: Record<string, { score: number; warning: number; critical: number }>;
  contributions: SensorContribution[];
  residuals: Record<string, number>;
  reasons: string[];
  guard: AnomalyAssessment["guard"];
  novelty: AnomalyAssessment["novelty"];
};

export type DriftEvent = {
  id: string;
  detected_at: string;
  machine_id: string | null;
  machine_tag: string | null;
  kind: string;
  method: string;
  feature: string | null;
  statistic: number;
  p_value: number | null;
  severity: string;
  recommendation: string | null;
  model_version: string;
  details: Record<string, unknown>;
};

export type AnomalySummary = {
  hours: number;
  total: number;
  critical: number;
  warning: number;
  alerts: number;
  unseen_patterns: number;
  out_of_distribution: number;
  unusual_machines: string[];
  drift_events: number;
  by_category: Record<string, number>;
  by_status: Record<string, number>;
  timeline: { start: string; warning: number; critical: number; alerts: number }[];
  contribution_note: string;
  layer_available: boolean;
};

export type ModelVersion = {
  version: string;
  status: string;
  parent: string | null;
  registered_at: string | null;
  promoted_at: string | null;
  created_at: string | null;
  note: string | null;
  data_range: string[] | null;
  readings: number | null;
  has_anomaly_layer: boolean | null;
  summary: Record<string, Record<string, number | string | null>>;
  gates: { passed: boolean; gates: { name: string; passed: boolean; detail: string }[] } | null;
};

export type ModelRegistry = {
  champion: string | null;
  served: string | null;
  versions: ModelVersion[];
  history: { action: string; version: string; from: string | null; at: string; reason: string }[];
  rules: string[];
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status?: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${config.apiBaseUrl}${path}`, { cache: "no-store", ...init });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiError("API unreachable");
  }
  if (!res.ok) {
    // FastAPI errors carry {"detail": string | validation-error[]}.
    let message = `Request failed (${res.status})`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") message = body.detail;
      else if (Array.isArray(body.detail) && body.detail.length > 0) {
        const first = body.detail[0] as { msg?: string };
        if (first.msg) message = first.msg;
      }
    } catch {
      // keep the generic message
    }
    throw new ApiError(message, res.status);
  }
  return (await res.json()) as T;
}

const get = <T>(path: string, signal?: AbortSignal) => request<T>(path, { signal });
const post = <T>(path: string, body?: unknown) =>
  request<T>(path, {
    method: "POST",
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const api = {
  health: (signal?: AbortSignal) => get<HealthResponse>("/api/v1/health", signal),
  overview: (signal?: AbortSignal) => get<DashboardOverview>("/api/v1/dashboard/overview", signal),
  machines: (signal?: AbortSignal) =>
    get<Page<MachineSummary>>("/api/v1/machines?limit=100", signal),
  machine: (id: string, signal?: AbortSignal) =>
    get<MachineDetail>(`/api/v1/machines/${encodeURIComponent(id)}`, signal),
  events: (id: string, signal?: AbortSignal) =>
    get<MachineEvent[]>(`/api/v1/machines/${encodeURIComponent(id)}/events?limit=8`, signal),
  readings: (id: string, minutes: number, signal?: AbortSignal) => {
    const start = new Date(Date.now() - minutes * 60_000).toISOString();
    const params = new URLSearchParams({ start, limit: "5000" });
    return get<ReadingSeries>(
      `/api/v1/machines/${encodeURIComponent(id)}/readings?${params}`,
      signal,
    );
  },
  model: (signal?: AbortSignal) => get<ModelInfo>("/api/v1/models/current", signal),
  predictions: {
    latest: (signal?: AbortSignal) => get<Prediction[]>("/api/v1/predictions/latest", signal),
    history: (id: string, hours: number, signal?: AbortSignal) => {
      const start = new Date(Date.now() - hours * 3_600_000).toISOString();
      return get<Prediction[]>(
        `/api/v1/machines/${encodeURIComponent(id)}/predictions?${new URLSearchParams({ start })}`,
        signal,
      );
    },
    health: (id: string, signal?: AbortSignal) =>
      get<HealthAssessment>(`/api/v1/machines/${encodeURIComponent(id)}/health`, signal),
    run: () => post<{ model_version: string; predicted: number; items: Prediction[] }>(
      "/api/v1/predictions/run",
    ),
  },
  anomalies: {
    summary: (hours: number, signal?: AbortSignal) =>
      get<AnomalySummary>(`/api/v1/anomalies/summary?hours=${hours}`, signal),
    list: (hours: number, signal?: AbortSignal) =>
      get<AnomalyEpisode[]>(`/api/v1/anomalies?hours=${hours}&limit=500`, signal),
    latest: (signal?: AbortSignal) => get<AnomalyAssessment[]>("/api/v1/anomalies/latest", signal),
    machine: (id: string, signal?: AbortSignal) =>
      get<{ latest: AnomalyAssessment | null; episodes: AnomalyEpisode[] }>(
        `/api/v1/machines/${encodeURIComponent(id)}/anomalies`,
        signal,
      ),
  },
  drift: {
    events: (hours: number, signal?: AbortSignal) =>
      get<DriftEvent[]>(`/api/v1/drift/events?hours=${hours}&limit=500`, signal),
  },
  registry: (signal?: AbortSignal) => get<ModelRegistry>("/api/v1/models", signal),
  simulator: {
    status: (signal?: AbortSignal) => get<SimulatorStatusOut>("/api/v1/simulator/status", signal),
    start: () => post<SimulatorStatusOut>("/api/v1/simulator/start"),
    stop: () => post<SimulatorStatusOut>("/api/v1/simulator/stop"),
    configure: (body: {
      publish_interval_s?: number;
      time_scale?: number;
      enabled_machines?: string[];
    }) => post<SimulatorStatusOut>("/api/v1/simulator/configure", body),
    scenario: (machineId: string, scenario: Scenario, intensity = 1) =>
      post<SimulatorStatusOut>(
        `/api/v1/simulator/machines/${encodeURIComponent(machineId)}/scenario`,
        { scenario, intensity },
      ),
    reset: (machineId: string) =>
      post<SimulatorStatusOut>(
        `/api/v1/simulator/machines/${encodeURIComponent(machineId)}/reset`,
      ),
  },
};
