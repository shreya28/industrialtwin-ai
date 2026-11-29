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
