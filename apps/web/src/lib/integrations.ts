// Integrations (milestone 11). Types mirror services/api/app/schemas/integrations.py.

import { ApiError, request } from "@/lib/api";
import { config } from "@/lib/config";

export const INTEGRATION_KINDS = ["mqtt", "opcua", "simulated", "weather"] as const;
export type IntegrationKind = (typeof INTEGRATION_KINDS)[number];
export type IntegrationStatus = "disabled" | "connecting" | "connected" | "degraded" | "error";

export const KIND_LABEL: Record<IntegrationKind, string> = {
  mqtt: "MQTT broker",
  opcua: "OPC UA server",
  simulated: "Simulated connector",
  weather: "Weather source",
};

export const STATUS_LABEL: Record<IntegrationStatus, string> = {
  disabled: "Disabled",
  connecting: "Connecting",
  connected: "Connected",
  degraded: "Degraded",
  error: "Error",
};

export type Integration = {
  id: string;
  kind: IntegrationKind;
  name: string;
  site_id: string | null;
  site_code: string | null;
  enabled: boolean;
  config: Record<string, unknown>;
  secret_env: string | null;
  secret_configured: boolean;
  status: IntegrationStatus;
  status_detail: string | null;
  simulated: boolean;
  last_attempt_at: string | null;
  last_success_at: string | null;
  last_error_at: string | null;
  last_error: string | null;
  counters: Record<string, number | string | null>;
  running: boolean;
  created_at: string;
  updated_at: string;
};

export type IntegrationEvent = {
  at: string;
  level: string;
  kind: string;
  message: string;
  detail: Record<string, unknown>;
};

export type ProbeResult = {
  ok: boolean;
  message: string;
  detail: Record<string, unknown>;
  simulated: boolean;
};

export type Catalog = {
  kinds: { kind: IntegrationKind; secret: string | null; schema: unknown; simulated: boolean }[];
  secret_env_pattern: string;
  scopes: { scope: string; description: string }[];
  webhook_events: { event: string; description: string }[];
  webhooks_available: boolean;
  integrations_running: boolean;
  api_key_requests_per_minute: number;
};

export type IntegrationHealth = {
  generated_at: string;
  integrations: Integration[];
  by_status: Partial<Record<IntegrationStatus, number>>;
  needs_attention: { id: string; name: string; status: IntegrationStatus; detail: string | null }[];
  integrations_running?: boolean;
  builtin_mqtt?: {
    enabled: boolean;
    connected: boolean;
    last_error: string | null;
    counters: Record<string, number | string | null>;
    queue_depth: number;
    dropped_write_failed: number;
  };
  webhooks?: {
    available: boolean;
    endpoints: number;
    enabled: number;
    pending: number;
    failed: number;
    delivered_24h: number;
    job_last_run_at: string | null;
  };
  api_keys?: {
    total: number;
    active: number;
    requests_1h: number;
    rate_limited_1h: number;
    server_errors_1h: number;
    requests_per_minute_default: number;
  };
};

export type ApiKey = {
  id: string;
  name: string;
  prefix: string;
  scopes: string[];
  all_sites: boolean;
  site_ids: string[];
  rate_limit_per_minute: number;
  created_at: string;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  active: boolean;
  requests_24h: number;
};
export type ApiKeyCreated = ApiKey & { key: string };

export type ApiRequestLog = {
  at: string;
  method: string;
  path: string;
  status_code: number;
  duration_ms: number;
  client_ip: string | null;
};

export type Webhook = {
  id: string;
  name: string;
  url: string;
  events: string[];
  site_ids: string[] | null;
  enabled: boolean;
  disabled_reason: string | null;
  secret_version: number;
  consecutive_failures: number;
  last_success_at: string | null;
  last_failure_at: string | null;
  pending: number;
  failed: number;
  delivered_24h: number;
  created_at: string;
};
export type WebhookCreated = Webhook & { secret: string };

export type Delivery = {
  id: string;
  event_type: string;
  event_key: string;
  status: "pending" | "delivered" | "failed";
  attempts: number;
  next_attempt_at: string | null;
  last_attempt_at: string | null;
  last_status_code: number | null;
  last_error: string | null;
  created_at: string;
  delivered_at: string | null;
  is_test: boolean;
  payload: Record<string, unknown>;
};

export type ImportKind = "machines" | "sensors";
export const EXPORT_DATASETS = [
  "machines",
  "sensors",
  "alerts",
  "incidents",
  "work_orders",
  "environment",
] as const;
export type ExportDataset = (typeof EXPORT_DATASETS)[number];

export type ImportRow = {
  line: number;
  key: string;
  action: "create" | "unchanged" | "conflict" | "error";
  errors: string[];
  differences: string[];
};
export type ImportPlan = {
  kind: ImportKind;
  counts: Record<ImportRow["action"], number>;
  rows: ImportRow[];
  created?: number;
};

/** A refused import (422) that still carries the row-level plan. */
export class ImportRefused extends Error {
  constructor(
    message: string,
    readonly plan: ImportPlan,
  ) {
    super(message);
    this.name = "ImportRefused";
  }
}

// --- helpers ---------------------------------------------------------------------------------

/** Starter configuration per kind. Placeholders the user must replace are plainly marked. */
export const CONFIG_TEMPLATES: Record<IntegrationKind, Record<string, unknown>> = {
  mqtt: {
    host: "broker.example.internal",
    port: 8883,
    tls: true,
    topics: ["plant/+/telemetry"],
    qos: 1,
    machine_from: "topic",
    machine_topic_level: 1,
    timestamp_field: "ts",
    timestamp_format: "iso",
    metrics: { temperature_c: "temp", vibration_mm_s: "vib" },
    min_interval_s: 0,
  },
  opcua: {
    endpoint: "opc.tcp://plc.example.internal:4840",
    sampling_interval_s: 5,
    timeout_s: 10,
    machines: [{ tag: "PMP-101", nodes: { temperature_c: "ns=2;s=PMP101.Temp" } }],
  },
  simulated: { interval_s: 5, tags: [] },
  weather: { provider: "open_meteo", latitude: 13.08, longitude: 80.27, interval_s: 900 },
};

/** Parses the JSON config editor; returns an error message instead of throwing. */
export function parseConfig(
  text: string,
): { ok: true; value: Record<string, unknown> } | { ok: false; error: string } {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch (e) {
    return { ok: false, error: `Configuration is not valid JSON: ${(e as Error).message}` };
  }
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return { ok: false, error: "Configuration must be a JSON object" };
  }
  return { ok: true, value: value as Record<string, unknown> };
}

/** Mirrors the API's rule for secret variable names (ITW_SECRET_…). */
export function validSecretEnv(name: string): boolean {
  return /^ITW_SECRET_[A-Z0-9_]{1,52}$/.test(name);
}

/** Tone used for a status chip. */
export function statusTone(status: IntegrationStatus): "ok" | "warn" | "bad" | "idle" {
  switch (status) {
    case "connected":
      return "ok";
    case "degraded":
    case "connecting":
      return "warn";
    case "error":
      return "bad";
    default:
      return "idle";
  }
}

/** "3 min ago" style label; null-safe. */
export function ago(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "never";
  const s = Math.round((now - new Date(iso).getTime()) / 1000);
  if (!Number.isFinite(s)) return "—";
  if (s < 5) return "just now";
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86_400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86_400)} d ago`;
}

/** The counters worth showing first, in a fixed order; others follow alphabetically. */
const COUNTER_ORDER = [
  "received",
  "queued",
  "stored",
  "duplicates",
  "rejected_invalid",
  "rejected_unknown_machine",
  "dropped",
  "reconnects",
];
export function orderedCounters(
  counters: Record<string, number | string | null>,
): [string, number | string | null][] {
  const entries = Object.entries(counters);
  const rank = (k: string) => {
    const i = COUNTER_ORDER.indexOf(k);
    return i === -1 ? COUNTER_ORDER.length : i;
  };
  return entries.sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b));
}

export function counterLabel(key: string): string {
  return key.replace(/_/g, " ");
}

// --- client ----------------------------------------------------------------------------------

const BASE = "/api/v1/integrations";
const enc = encodeURIComponent;
const get = <T>(path: string, signal?: AbortSignal) => request<T>(`${BASE}${path}`, { signal });
const send = <T>(method: "POST" | "PATCH" | "DELETE", path: string, body?: unknown) =>
  request<T>(`${BASE}${path}`, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

/** Import commit: a 422 carries the plan under `detail`, which `request` would flatten. */
async function commitImport(kind: ImportKind, csv: string): Promise<ImportPlan> {
  let res: Response;
  try {
    res = await fetch(`${config.apiBaseUrl}${BASE}/import/${kind}/commit`, {
      method: "POST",
      cache: "no-store",
      credentials: "include",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ csv }),
    });
  } catch {
    throw new ApiError("API unreachable");
  }
  const body = (await res.json().catch(() => null)) as
    | (ImportPlan & { detail?: unknown })
    | { detail?: unknown }
    | null;
  if (res.ok) return body as ImportPlan;
  const detail = body?.detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail) && "rows" in detail) {
    const d = detail as ImportPlan & { message?: string };
    throw new ImportRefused(d.message ?? "Import refused", d);
  }
  const message =
    typeof detail === "string"
      ? detail
      : Array.isArray(detail) && (detail[0] as { msg?: string })?.msg
        ? String((detail[0] as { msg?: string }).msg)
        : `Request failed (${res.status})`;
  throw new ApiError(message, res.status);
}

/** Exports are downloaded with the session cookie, then saved through an object URL. */
export function exportUrl(dataset: ExportDataset, siteId: string | null): string {
  const params = new URLSearchParams();
  if (siteId) params.set("site_id", siteId);
  const q = params.size ? `?${params}` : "";
  return `${config.apiBaseUrl}${BASE}/export/${dataset}${q}`;
}

export async function downloadCsv(url: string, filename: string): Promise<void> {
  const res = await fetch(url, { credentials: "include", cache: "no-store" });
  if (!res.ok) {
    let message = `Download failed (${res.status})`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      // keep the generic message
    }
    throw new ApiError(message, res.status);
  }
  const blob = await res.blob();
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(href);
}

export const integrationsApi = {
  catalog: (signal?: AbortSignal) => get<Catalog>("/catalog", signal),
  health: (signal?: AbortSignal) => get<IntegrationHealth>("/health", signal),
  list: (signal?: AbortSignal) => get<Integration[]>("", signal),
  create: (body: {
    kind: IntegrationKind;
    name: string;
    site_id: string;
    config: Record<string, unknown>;
    secret_env?: string | null;
    enabled?: boolean;
  }) => send<Integration>("POST", "", body),
  update: (
    id: string,
    body: Partial<{
      name: string;
      site_id: string;
      config: Record<string, unknown>;
      secret_env: string | null;
      enabled: boolean;
    }>,
  ) => send<Integration>("PATCH", `/${enc(id)}`, body),
  remove: (id: string) => send<null>("DELETE", `/${enc(id)}`),
  test: (id: string) => send<ProbeResult>("POST", `/${enc(id)}/test`),
  retry: (id: string) => send<Integration>("POST", `/${enc(id)}/retry`),
  events: (id: string, signal?: AbortSignal) =>
    get<IntegrationEvent[]>(`/${enc(id)}/events`, signal),

  apiKeys: {
    list: (signal?: AbortSignal) => get<ApiKey[]>("/api-keys", signal),
    create: (body: {
      name: string;
      scopes: string[];
      all_sites: boolean;
      site_ids: string[];
      expires_at: string | null;
      rate_limit_per_minute?: number | null;
    }) => send<ApiKeyCreated>("POST", "/api-keys", body),
    revoke: (id: string) => send<ApiKey>("POST", `/api-keys/${enc(id)}/revoke`),
    requests: (id: string, signal?: AbortSignal) =>
      get<ApiRequestLog[]>(`/api-keys/${enc(id)}/requests`, signal),
  },

  webhooks: {
    list: (signal?: AbortSignal) => get<Webhook[]>("/webhooks", signal),
    create: (body: {
      name: string;
      url: string;
      events: string[];
      site_ids: string[] | null;
      enabled: boolean;
    }) => send<WebhookCreated>("POST", "/webhooks", body),
    update: (
      id: string,
      body: Partial<{
        name: string;
        url: string;
        events: string[];
        site_ids: string[] | null;
        all_sites: boolean;
        enabled: boolean;
      }>,
    ) => send<Webhook>("PATCH", `/webhooks/${enc(id)}`, body),
    remove: (id: string) => send<null>("DELETE", `/webhooks/${enc(id)}`),
    rotate: (id: string) => send<WebhookCreated>("POST", `/webhooks/${enc(id)}/rotate-secret`),
    test: (id: string) => send<Delivery>("POST", `/webhooks/${enc(id)}/test`),
    retry: (id: string, deliveryId?: string) =>
      send<{ queued: number }>(
        "POST",
        `/webhooks/${enc(id)}/retry${deliveryId ? `?delivery_id=${enc(deliveryId)}` : ""}`,
      ),
    deliveries: (id: string, signal?: AbortSignal) =>
      get<Delivery[]>(`/webhooks/${enc(id)}/deliveries`, signal),
  },

  csv: {
    templateUrl: (kind: ImportKind) => `${config.apiBaseUrl}${BASE}/import/${kind}/template`,
    preview: (kind: ImportKind, csv: string) =>
      send<ImportPlan>("POST", `/import/${kind}/preview`, { csv }),
    commit: commitImport,
  },
};
