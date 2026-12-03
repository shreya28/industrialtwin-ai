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

// --- Simulation lab (services/api/app/schemas/simulation.py) ---------------------------
// Every result is a digital-twin simulation; physical machine control is disabled.

export const TWIN_SCENARIOS = [
  "degradation",
  "bearing_wear",
  "overheating",
  "pressure_drop",
  "power_surge",
] as const;
export type TwinScenario = (typeof TWIN_SCENARIOS)[number];

export type OperatingPoint = {
  load_pct: number;
  speed_pct: number | null;
  ambient_c: number | null;
};

type Envelope = { simulated: true; physical_control: "disabled"; note: string };

export type TwinContext = {
  current: OperatingPoint;
  current_source: "latest reading" | "nameplate" | "request";
  reading_at: string | null;
  start_health: number;
  health_source: "latest prediction" | "nameplate" | "request";
  prediction_at: string | null;
};

export type Range = { min: number; max: number; unit: string };

export type MachineParameters = Envelope & {
  machine_id: string;
  machine_tag: string;
  machine_type: MachineType;
  speed_control: "vfd" | "fixed";
  nameplate: Record<string, string | number | boolean>;
  controls: {
    load_pct: Range;
    speed_pct: Range | null;
    ambient_c: Range;
    scenarios: TwinScenario[];
    max_horizon_min: number;
    levers: ("load" | "speed")[];
  };
  context: TwinContext;
  current_output_pct: number;
  rl_policy_available: boolean;
  model_available: boolean;
};

export type Delta = {
  baseline: number | null;
  modified: number | null;
  change: number | null;
  change_pct: number | null;
};

export type SeriesRow = {
  minute: number;
  temperature_c: number;
  vibration_mm_s: number;
  pressure_bar: number;
  rpm: number;
  power_kw: number;
  current_a: number;
  health: number;
  output_frac: number;
};

export type RunSummary = {
  minutes: number;
  metrics: Record<string, { mean: number; min: number; max: number }>;
  energy_kwh: number;
  mean_power_kw: number | null;
  output_pct: number;
  energy_per_output_kwh: number | null;
  health_start: number;
  health_end: number;
  health_stress: { index: number; thermal_ageing: number; vibration: number };
  limits: {
    alarm_proximity: number;
    sensors: Record<string, { minutes_beyond_warning: number; minutes_beyond_alarm: number }>;
  };
};

export type ModelOutlook =
  | { available: false; reason: string }
  | {
      available: true;
      model_version: string;
      failure_risk: number;
      failure_risk_level: RiskLevel;
      degradation: number;
      anomaly_severity: string | null;
      anomaly_status: string | null;
      out_of_range_features: string[];
    };

export type WhatIfRun = {
  point: OperatingPoint;
  expected_output_pct: number;
  summary: RunSummary;
  series: SeriesRow[];
};

export type WhatIfResult = Envelope & {
  machine_id: string;
  machine_tag: string;
  context: TwinContext;
  horizon_min: number;
  model_version: string | null;
  run_id: string | null;
  result: {
    baseline: WhatIfRun;
    modified: WhatIfRun;
    comparison: Record<string, Delta>;
    condition: {
      scenario: TwinScenario;
      intensity: number;
      start_min: number;
      applies_to: "modified" | "both";
    } | null;
    model_outlook?: { baseline: ModelOutlook; modified: ModelOutlook; note: string };
  };
};

export type Objectives = {
  energy_kw: number;
  health_stress: number;
  energy_per_output: number;
  downtime_risk: number;
};

export type Candidate = {
  point: OperatingPoint;
  objectives: Objectives;
  output_pct: number;
  feasible: boolean;
  violations: string[];
  risk_source: string;
  pareto: boolean;
  score: number | null;
};

export type Recommendation = {
  kind: "optimize" | "keep" | "constraint";
  title: string;
  actions: string[];
  why: string[];
  expected: Record<
    string,
    { current: number; recommended: number; change: number; change_pct?: number | null; unit: string }
  >;
  simulated: true;
  note: string;
};

export type Weights = { energy: number; health: number; efficiency: number; risk: number };

export type OptimizeResult = Envelope & {
  machine_id: string;
  machine_tag: string;
  context: TwinContext;
  demand_pct: number;
  weights: Weights;
  model_version: string | null;
  run_id: string | null;
  recommendations: Recommendation[];
  result:
    | {
        status: "ok";
        evaluated: number;
        feasible: number;
        pareto: Candidate[];
        finalists: Candidate[];
        baseline: Candidate;
        best: Candidate | null;
        recommend_change: boolean;
        weighted_gain_pct: number;
        risk_source: string;
      }
    | { status: "infeasible"; detail: string; baseline: Candidate; evaluated: number };
};

export type MachineRecommendations = Envelope & {
  machine_id: string;
  machine_tag: string;
  context: TwinContext;
  demand_pct: number;
  items: Recommendation[];
  weighted_gain_pct: number | null;
  model_version: string | null;
};

export type Controller = "rl" | "demand_following" | "nominal";

export type EpisodeStep = {
  minute: number;
  demand: number;
  output: number;
  load_pct: number;
  speed_pct: number | null;
  power_kw: number;
  max_temperature_c: number;
  max_vibration_mm_s: number;
};

export type EpisodeMetric =
  | "reward"
  | "energy_kwh"
  | "demand_served_pct"
  | "unmet_output_h"
  | "warning_minutes"
  | "alarm_minutes"
  | "mean_stress"
  | "shield_interventions";

export type Episode = Record<EpisodeMetric, number> & { seed: number; trace: EpisodeStep[] };

export type PairedDiff = { mean: number; ci95: [number, number] | null; pct_of_baseline: number | null };

export type RlTrainingReport = {
  machine_id: string;
  machine_type: string;
  levers: string[];
  algorithm: string;
  timesteps: number;
  seed: number;
  train_seconds: number;
  trained_at: string;
  note: string;
  evaluation: {
    episodes: number;
    seeds: number[];
    summary: Record<Controller, Record<EpisodeMetric, { mean: number; std: number }>>;
    rl_minus_baseline: Record<"demand_following" | "nominal", Record<string, PairedDiff>>;
    example: Record<Controller, EpisodeStep[]>;
  };
};

export type RlReport<R> = Envelope & { machine_id: string; machine_tag: string; report: R };

export type SimulationRunSummary = {
  id: string;
  machine_id: string;
  machine_tag: string | null;
  kind: "what_if" | "optimization";
  name: string;
  created_at: string;
  model_version: string | null;
  headline: Record<string, unknown>;
};

export type SimulationRun = SimulationRunSummary & {
  simulated: true;
  physical_control: "disabled";
  parameters: Record<string, unknown>;
  result: Record<string, unknown>;
};

export type WhatIfRequest = {
  machine_id: string;
  modified: OperatingPoint;
  baseline?: OperatingPoint | null;
  condition?: {
    scenario: TwinScenario;
    intensity: number;
    start_min: number;
    applies_to: "modified" | "both";
  } | null;
  horizon_min: number;
  include_model_outlook?: boolean;
  save?: boolean;
  name?: string | null;
};

export type OptimizeRequest = {
  machine_id: string;
  demand_pct?: number | null;
  current?: OperatingPoint | null;
  weights: Weights;
  use_model?: boolean;
  save?: boolean;
  name?: string | null;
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

/** Fired when the API answers 401: the session ended, so the app shows the sign-in page. */
export const UNAUTHORIZED_EVENT = "industrialtwin:unauthorized";

// --- site scope (milestone 8) ----------------------------------------------------------------

/**
 * The site chosen in the header (null = all the caller's sites). List endpoints below accept
 * `site_id`; it is added to those GET requests so every view follows the selector. The API
 * still enforces access: a site the caller cannot reach answers 404.
 */
let siteScope: string | null = null;

export function setSiteScope(siteId: string | null): void {
  siteScope = siteId;
}

export function getSiteScope(): string | null {
  return siteScope;
}

const SITE_SCOPED_PATHS = new Set([
  "/api/v1/assets",
  "/api/v1/machines",
  "/api/v1/dashboard/overview",
  "/api/v1/predictions/latest",
  "/api/v1/anomalies",
  "/api/v1/anomalies/latest",
  "/api/v1/anomalies/summary",
  "/api/v1/sensors/latest",
  "/api/v1/alerts",
  "/api/v1/incidents",
  "/api/v1/work-orders",
  "/api/v1/maintenance/recommendations",
  "/api/v1/operations/summary",
  "/api/v1/operations/machines",
]);

/** Adds `site_id` to scoped list requests when a site is selected and none is given. */
export function scopedPath(path: string, siteId: string | null = siteScope): string {
  if (!siteId) return path;
  const [base, search = ""] = path.split("?", 2);
  if (!SITE_SCOPED_PATHS.has(base)) return path;
  const params = new URLSearchParams(search);
  if (params.has("site_id")) return path;
  params.set("site_id", siteId);
  return `${base}?${params}`;
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  const method = (init?.method ?? "GET").toUpperCase();
  const url = method === "GET" ? scopedPath(path) : path;
  try {
    // The session is an httpOnly cookie set by the API; `include` sends it cross-port.
    res = await fetch(`${config.apiBaseUrl}${url}`, {
      cache: "no-store",
      credentials: "include",
      ...init,
    });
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
    if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/api/v1/auth/")) {
      window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
    }
    throw new ApiError(message, res.status);
  }
  if (res.status === 204) return null as T; // no content (DELETE)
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
  simulations: {
    parameters: (id: string, signal?: AbortSignal) =>
      get<MachineParameters>(
        `/api/v1/simulations/machines/${encodeURIComponent(id)}/parameters`,
        signal,
      ),
    whatIf: (body: WhatIfRequest) => post<WhatIfResult>("/api/v1/simulations/what-if", body),
    optimize: (body: OptimizeRequest) =>
      post<OptimizeResult>("/api/v1/simulations/optimize", body),
    recommendations: (id: string, signal?: AbortSignal) =>
      get<MachineRecommendations>(
        `/api/v1/simulations/machines/${encodeURIComponent(id)}/recommendations`,
        signal,
      ),
    rl: (id: string, signal?: AbortSignal) =>
      get<RlReport<RlTrainingReport>>(
        `/api/v1/simulations/machines/${encodeURIComponent(id)}/rl`,
        signal,
      ),
    rlEpisode: (id: string, seed: number) =>
      post<RlReport<{ seed: number; runs: Record<Controller, Episode> }>>(
        `/api/v1/simulations/machines/${encodeURIComponent(id)}/rl/episode?seed=${seed}`,
      ),
    runs: (machineId?: string, signal?: AbortSignal) =>
      get<SimulationRunSummary[]>(
        `/api/v1/simulations/runs${machineId ? `?machine_id=${encodeURIComponent(machineId)}` : ""}`,
        signal,
      ),
    run: (runId: string, signal?: AbortSignal) =>
      get<SimulationRun>(`/api/v1/simulations/runs/${encodeURIComponent(runId)}`, signal),
    deleteRun: (runId: string) =>
      request<null>(`/api/v1/simulations/runs/${encodeURIComponent(runId)}`, { method: "DELETE" }),
  },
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
