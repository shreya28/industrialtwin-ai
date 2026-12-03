// AI Copilot (milestone 10). Types mirror services/api/app/schemas/copilot.py.

import { request } from "@/lib/api";

export type PageContext = {
  machine_id?: string;
  site_id?: string;
  incident_id?: string;
  alert_id?: string;
  work_order_id?: string;
  page?: "machine" | "site" | "fleet" | "alert" | "incident" | "analytics" | "maintenance" | "anomalies";
};

export const CONTEXT_KEYS = ["machine_id", "site_id", "incident_id", "alert_id", "work_order_id"] as const;

export type CopilotStatus = {
  enabled: boolean;
  provider: string;
  configured: boolean;
  mode: "model" | "grounded";
  model: string | null;
  fast_model: string | null;
  server_side_fallback: boolean;
  requests_per_minute: number;
  daily_token_limit: number;
  tokens_used_today: number;
  max_tool_calls: number;
  tools: string[];
};

export type ConversationSummary = {
  id: string;
  title: string;
  context: Record<string, string>;
  created_at: string;
  updated_at: string;
  messages: number;
  last_message_at: string | null;
};

export type Source = {
  type: string;
  id: string;
  label: string;
  link: string | null;
  at: string | null;
};

export type ToolCallRecord = {
  name: string;
  input: Record<string, unknown>;
  ok: boolean;
  error: string | null;
  duration_ms: number;
  records: number;
};

export type ChartSpec = {
  kind: "bar" | "line";
  title: string;
  metric: string;
  label: string;
  unit: string;
  group_by: "period" | "site" | "machine";
  granularity: string;
  timezone: string;
  rows: { x: string; value: number | null }[];
  data_source: string | null;
  link: string;
};

export type WorkOrderDraft = {
  type: "create_work_order";
  machine_tag: string;
  site_id: string | null;
  allowed: boolean;
  requires_confirmation: true;
  existing_open: { ref: string; id: string; title: string; status: string; priority: string }[];
  body: {
    asset_id: string;
    title: string;
    issue: string;
    recommended_action: string;
    priority: "low" | "medium" | "high" | "urgent";
    due_at: string | null;
    incident_id: string | null;
    recommendation_key: string | null;
  };
};

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string;
  mode: "model" | "grounded" | "error" | null;
  sources: Source[];
  tool_calls: ToolCallRecord[];
  chart: ChartSpec | null;
  actions: WorkOrderDraft[];
  warnings: string[];
  model: string | null;
  error: string | null;
  site_ids: string[];
  withheld: boolean;
};

export type Conversation = ConversationSummary & { message_list: Message[] };

export type Exchange = {
  conversation: ConversationSummary;
  user_message: Message | null;
  assistant_message: Message;
};

export type Fact = {
  statement: string;
  source: string;
  at: string | null;
  link: string | null;
  level: "info" | "warning" | "alarm";
};

export type PredictionEvidence = {
  kind: "health" | "anomaly";
  statement: string;
  model_version: string | null;
  confidence: string | null;
  data_completeness: number | null;
  at: string | null;
  stale: boolean;
  link: string | null;
};

export type Diagnosis = {
  machine: { id: string; tag: string; name: string; type: string; site: string; link: string };
  generated_at: string;
  facts: Fact[];
  predictions: PredictionEvidence[];
  unavailable: string[];
  freshness: {
    last_reading_at?: string | null;
    reading_age_minutes?: number | null;
    prediction_at?: string | null;
    prediction_age_minutes?: number | null;
  };
  evidence_coverage: "low" | "medium" | "high";
  coverage_reasons: string[];
  interpretation: string | null;
  interpretation_note: string;
  mode: "model" | "grounded";
  sources: Source[];
};

export type PredictiveRec = {
  key: string;
  tag: string;
  kind: string;
  title: string;
  issue: string;
  recommended_action: string;
  priority: "low" | "medium" | "high" | "urgent";
  due_at: string | null;
  evidence: Record<string, unknown>;
  simulated: boolean;
};

export type OperationalRec = {
  ref: string;
  tag: string;
  kind: string;
  title: string;
  action: string;
  severity: string;
  impact: string;
  confidence: string;
  evidence: string | null;
  status: string;
  work_order: string | null;
  simulated: boolean;
  last_detected_at: string;
};

export type OpenWorkOrder = {
  ref: string;
  tag: string;
  title: string;
  priority: string;
  status: string;
  assignee: string | null;
  due_at: string | null;
  overdue: boolean;
};

export type MaintenanceAssist = {
  predictive: PredictiveRec[];
  operational: OperationalRec[];
  open_work_orders: OpenWorkOrder[];
  can_create_work_orders: boolean;
  sources: Source[];
  unavailable: string[];
};

export type UsageBucket = {
  kind: string;
  mode: string;
  requests: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost_usd: number | null;
  avg_latency_ms: number;
  errors: number;
};

export type Usage = {
  scope: "me" | "organization";
  days: number;
  requests: number;
  tokens: number;
  cost_usd: number | null;
  cost_note: string;
  errors: number;
  avg_latency_ms: number;
  by_kind: UsageBucket[];
  daily_token_limit: number;
  tokens_used_today: number;
};

const BASE = "/api/v1/copilot";

function send<T>(path: string, method: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export const copilotApi = {
  status: (signal?: AbortSignal) => request<CopilotStatus>(`${BASE}/status`, { signal }),
  conversations: (q?: string, signal?: AbortSignal) =>
    request<ConversationSummary[]>(
      `${BASE}/conversations${q ? `?${new URLSearchParams({ q })}` : ""}`,
      { signal },
    ),
  conversation: (id: string, signal?: AbortSignal) =>
    request<Conversation>(`${BASE}/conversations/${id}`, { signal }),
  create: (context?: PageContext) =>
    send<ConversationSummary>(`${BASE}/conversations`, "POST", context ? { context } : {}),
  rename: (id: string, title: string) =>
    send<ConversationSummary>(`${BASE}/conversations/${id}`, "PATCH", { title }),
  remove: (id: string) => send<null>(`${BASE}/conversations/${id}`, "DELETE"),
  ask: (id: string, content: string, context?: PageContext) =>
    send<Exchange>(`${BASE}/conversations/${id}/messages`, "POST", {
      content,
      ...(context && Object.keys(context).length ? { context } : {}),
    }),
  retry: (id: string) => send<Exchange>(`${BASE}/conversations/${id}/retry`, "POST"),
  diagnose: (machineId: string) => send<Diagnosis>(`${BASE}/machines/${machineId}/diagnosis`, "POST"),
  maintenance: (params: { site_id?: string; machine_id?: string } = {}, signal?: AbortSignal) => {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v) as [string, string][]);
    return request<MaintenanceAssist>(`${BASE}/maintenance${q.size ? `?${q}` : ""}`, { signal });
  },
  draft: (body: Record<string, unknown>) => send<WorkOrderDraft>(`${BASE}/maintenance/draft`, "POST", body),
  usage: (scope: "me" | "organization", days = 7, signal?: AbortSignal) =>
    request<Usage>(`${BASE}/usage?${new URLSearchParams({ scope, days: String(days) })}`, { signal }),
  /** Creates the work order the user confirmed, through the normal work-order endpoint. */
  createWorkOrder: (body: WorkOrderDraft["body"]) =>
    send<{ id: string; number: number }>("/api/v1/work-orders", "POST", body),
};

// --- pure helpers (unit-tested) -------------------------------------------------------------

/** The page context carried in a /copilot URL (?machine_id=…&q=…). Unknown keys are dropped. */
export function contextFromParams(params: URLSearchParams): PageContext {
  const ctx: PageContext = {};
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  for (const key of CONTEXT_KEYS) {
    const v = params.get(key);
    if (v && uuid.test(v)) ctx[key] = v;
  }
  const page = params.get("page");
  const pages: NonNullable<PageContext["page"]>[] = [
    "machine",
    "site",
    "fleet",
    "alert",
    "incident",
    "analytics",
    "maintenance",
    "anomalies",
  ];
  if (page && (pages as string[]).includes(page)) ctx.page = page as PageContext["page"];
  return ctx;
}

/** A link that opens the copilot about something, optionally asking a question at once. */
export function copilotHref(context: PageContext = {}, question?: string): string {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(context)) if (v) params.set(k, v);
  if (question) params.set("q", question);
  const s = params.toString();
  return s ? `/copilot?${s}` : "/copilot";
}

export type Block =
  | { kind: "paragraph"; spans: Span[] }
  | { kind: "list"; ordered: boolean; items: Span[][] }
  | { kind: "heading"; spans: Span[] };
export type Span = { text: string; bold: boolean; code: boolean };

/** Inline markup: **bold** and `code`. Everything else is plain text (never HTML). */
export function parseInline(text: string): Span[] {
  const spans: Span[] = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  for (const m of text.matchAll(re)) {
    const i = m.index ?? 0;
    if (i > last) spans.push({ text: text.slice(last, i), bold: false, code: false });
    const token = m[0];
    if (token.startsWith("**")) spans.push({ text: token.slice(2, -2), bold: true, code: false });
    else spans.push({ text: token.slice(1, -1), bold: false, code: true });
    last = i + token.length;
  }
  if (last < text.length) spans.push({ text: text.slice(last), bold: false, code: false });
  return spans;
}

/** A small, safe subset of Markdown for answers: paragraphs, bullet and numbered lists,
 * headings, bold and code. Rendered as React elements, so record text cannot inject HTML. */
export function parseAnswer(text: string): Block[] {
  const blocks: Block[] = [];
  let para: string[] = [];
  let list: { ordered: boolean; items: Span[][] } | null = null;
  const flushPara = () => {
    if (para.length) blocks.push({ kind: "paragraph", spans: parseInline(para.join(" ")) });
    para = [];
  };
  const flushList = () => {
    if (list) blocks.push({ kind: "list", ...list });
    list = null;
  };
  for (const raw of text.split("\n")) {
    const line = raw.trimEnd();
    const bullet = /^\s*[-*•]\s+(.*)$/.exec(line);
    const numbered = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    const heading = /^#{1,4}\s+(.*)$/.exec(line);
    if (!line.trim()) {
      flushPara();
      flushList();
    } else if (heading) {
      flushPara();
      flushList();
      blocks.push({ kind: "heading", spans: parseInline(heading[1]) });
    } else if (bullet || numbered) {
      flushPara();
      const ordered = Boolean(numbered);
      const current = list as { ordered: boolean; items: Span[][] } | null;
      if (current && current.ordered !== ordered) flushList();
      if (!list) list = { ordered, items: [] };
      (list as { ordered: boolean; items: Span[][] }).items.push(parseInline((bullet ?? numbered)![1]));
    } else {
      flushList();
      para.push(line.trim());
    }
  }
  flushPara();
  flushList();
  return blocks;
}

/** Only links into this app are followed (records never carry external links). */
export function safeLink(link: string | null): string | null {
  return link && link.startsWith("/") && !link.startsWith("//") ? link : null;
}

export const SOURCE_LABEL: Record<string, string> = {
  machine: "Machine",
  prediction: "Prediction",
  anomaly: "Anomaly",
  alert: "Alert",
  incident: "Incident",
  work_order: "Work order",
  recommendation: "Recommendation",
  analytics: "Analytics",
  fleet: "Fleet",
  simulation: "Simulation",
};

export const TOOL_LABEL: Record<string, string> = {
  list_machines: "Listed machines",
  get_machine_status: "Read machine status",
  get_sensor_trend: "Read sensor trend",
  get_failure_risk: "Read failure-risk predictions",
  get_health_change: "Compared health predictions",
  get_anomalies: "Read anomaly history",
  list_alerts: "Listed alerts",
  list_incidents: "Listed incidents",
  get_incident: "Read incident",
  list_work_orders: "Listed work orders",
  get_maintenance_recommendations: "Read maintenance recommendations",
  get_fleet_overview: "Read fleet overview",
  get_energy_analytics: "Read energy analytics",
  get_operations_analytics: "Read operations analytics",
  get_analytics_insights: "Read analytics insights",
  make_chart: "Built a chart",
  get_simulation_recommendations: "Ran simulated recommendations",
  compare_optimization: "Compared simulated optimisation",
  get_machine_timeline: "Read machine timeline",
  propose_work_order: "Drafted a work order",
};

export const SUGGESTIONS: { label: string; question: string; needs?: keyof PageContext }[] = [
  { label: "Highest failure risk", question: "Which machine has the highest failure risk?" },
  { label: "Maintenance soon", question: "Which machines need maintenance soon?" },
  { label: "Energy across sites", question: "Compare energy consumption across sites for the last 7 days" },
  { label: "Today's critical incidents", question: "Summarise today's critical incidents" },
  { label: "Active critical alerts", question: "List the active critical alerts" },
  {
    label: "Why is this machine abnormal?",
    question: "Why is this machine showing abnormal readings?",
    needs: "machine_id",
  },
  {
    label: "Health change, 24 h",
    question: "How has this machine's health changed over the last 24 hours?",
    needs: "machine_id",
  },
];

export function suggestionsFor(context: PageContext): typeof SUGGESTIONS {
  return SUGGESTIONS.filter((s) => !s.needs || context[s.needs]).slice(0, 6);
}

export function fmtTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

export function fmtUsd(n: number | null): string {
  if (n === null) return "not priced";
  if (n === 0) return "$0";
  return n < 0.01 ? "<$0.01" : `$${n.toFixed(2)}`;
}
