// Milestone 7: alerts, incidents, maintenance work orders, notifications.
// Types mirror services/api/app/schemas/operations.py.

import { request, type Page } from "@/lib/api";

export const SEVERITIES = ["info", "warning", "high", "critical"] as const;
export type Severity = (typeof SEVERITIES)[number];
export const ALERT_STATUSES = ["active", "acknowledged", "resolved"] as const;
export type AlertStatus = (typeof ALERT_STATUSES)[number];
export const ALERT_RULES = ["threshold", "offline", "failure_risk", "health", "anomaly"] as const;
export type AlertRule = (typeof ALERT_RULES)[number];
export const INCIDENT_STATUSES = [
  "open",
  "acknowledged",
  "investigating",
  "resolved",
  "closed",
] as const;
export type IncidentStatus = (typeof INCIDENT_STATUSES)[number];
export const WORK_ORDER_STATUSES = [
  "pending",
  "scheduled",
  "in_progress",
  "completed",
  "cancelled",
] as const;
export type WorkOrderStatus = (typeof WORK_ORDER_STATUSES)[number];
export const PRIORITIES = ["low", "medium", "high", "urgent"] as const;
export type Priority = (typeof PRIORITIES)[number];
export const ROLES = ["operator", "technician", "engineer", "manager"] as const;
export type Role = (typeof ROLES)[number];

export type UserRef = { id: string; name: string; role: Role };
export type User = UserRef & {
  email: string;
  active: boolean;
  created_at: string;
  updated_at: string;
};
export type IncidentRef = { id: string; number: number; status: IncidentStatus };

export type Alert = {
  id: string;
  asset_id: string;
  machine_tag: string;
  machine_name: string;
  rule: AlertRule;
  severity: Severity;
  peak_severity: Severity;
  status: AlertStatus;
  title: string;
  description: string;
  recommended_action: string;
  source_type: string;
  source_id: string | null;
  source_link: string | null;
  evidence: Record<string, unknown>;
  simulated: boolean;
  first_seen_at: string;
  last_seen_at: string;
  cleared_since: string | null;
  occurrences: number;
  acknowledged_at: string | null;
  acknowledged_by: UserRef | null;
  resolved_at: string | null;
  resolution: string | null;
  incident: IncidentRef | null;
  duration_s: number;
};

export type TimelineEvent = {
  id: string;
  at: string;
  kind: string;
  actor: UserRef | null;
  from_status: string | null;
  to_status: string | null;
  note: string | null;
  data: Record<string, unknown>;
};

export type WorkOrderRef = {
  id: string;
  number: number;
  title: string;
  status: WorkOrderStatus;
  priority: Priority;
};

export type IncidentSummary = {
  id: string;
  number: number;
  asset_id: string;
  machine_tag: string;
  title: string;
  severity: Severity;
  status: IncidentStatus;
  assignee: UserRef | null;
  opened_at: string;
  acknowledged_at: string | null;
  resolved_at: string | null;
  closed_at: string | null;
  alert_count: number;
  time_to_acknowledge_s: number | null;
  time_to_resolve_s: number | null;
  open_duration_s: number;
};

export type IncidentDetail = IncidentSummary & {
  description: string;
  root_cause: string | null;
  resolution: string | null;
  investigating_at: string | null;
  created_by: UserRef | null;
  machine_name: string;
  alerts: Alert[];
  events: TimelineEvent[];
  work_orders: WorkOrderRef[];
};

export type WorkOrderSummary = {
  id: string;
  number: number;
  asset_id: string;
  machine_tag: string;
  title: string;
  priority: Priority;
  status: WorkOrderStatus;
  source: string;
  assignee: UserRef | null;
  due_at: string | null;
  scheduled_for: string | null;
  completed_at: string | null;
  created_at: string;
  overdue: boolean;
};

export type WorkOrderDetail = WorkOrderSummary & {
  machine_name: string;
  issue: string;
  recommended_action: string;
  recommendation_key: string | null;
  created_by: UserRef | null;
  incident: IncidentRef | null;
  alert_id: string | null;
  prediction_id: string | null;
  evidence: Record<string, unknown>;
  started_at: string | null;
  completion_notes: string | null;
  updated_at: string;
  events: TimelineEvent[];
};

export type MaintenanceRecommendation = {
  key: string;
  asset_id: string;
  machine_tag: string;
  kind: "wear" | "failure_risk" | "anomaly";
  title: string;
  issue: string;
  recommended_action: string;
  priority: Priority;
  due_at: string;
  prediction_id: string | null;
  evidence: Record<string, unknown>;
  simulated: boolean;
};

export type Notification = {
  id: string;
  created_at: string;
  kind: string;
  severity: Severity;
  title: string;
  body: string;
  link: string | null;
  entity_type: string | null;
  entity_id: string | null;
  read_at: string | null;
};

export type OperationsSummary = {
  active_alerts: Record<Severity, number>;
  active_alerts_total: number;
  unacknowledged_alerts: number;
  open_incidents: Record<string, number>;
  open_incidents_total: number;
  unresolved_critical: number;
  work_orders: Record<string, number>;
  overdue_work_orders: number;
  engine_last_run_at: string | null;
  simulated: boolean;
};

export type MachineOperations = {
  asset_id: string;
  machine_tag: string;
  machine_name: string;
  active_alerts: number;
  worst_active_severity: Severity | null;
  incidents_total: number;
  incidents_open: number;
  last_incident_at: string | null;
  work_orders_open: number;
  maintenance_completed: number;
  last_maintenance_at: string | null;
};

export type TimelineItem = {
  at: string;
  kind:
    | "alert_raised"
    | "alert_resolved"
    | "incident_opened"
    | "incident_status"
    | "work_order_created"
    | "work_order_status";
  title: string;
  detail: string | null;
  severity: Severity | null;
  status: string | null;
  entity_type: string;
  entity_id: string;
  link: string;
};

export type AuditEntry = {
  id: string;
  at: string;
  actor: UserRef | null;
  action: string;
  entity_type: string;
  entity_id: string;
  changes: Record<string, unknown>;
};

// --- client --------------------------------------------------------------------------------

type Params = Record<string, string | number | boolean | string[] | null | undefined>;

/** Query string from params, skipping empty values and repeating array values. */
export function query(params: Params): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => q.append(k, x));
    else q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

const V1 = "/api/v1";
const enc = encodeURIComponent;
const get = <T>(path: string, signal?: AbortSignal) => request<T>(`${V1}${path}`, { signal });
const send = <T>(method: "POST" | "PATCH", path: string, body?: unknown) =>
  request<T>(`${V1}${path}`, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const ops = {
  summary: (signal?: AbortSignal) => get<OperationsSummary>("/operations/summary", signal),
  machines: (params: Params, signal?: AbortSignal) =>
    get<Page<MachineOperations>>(`/operations/machines${query(params)}`, signal),
  timeline: (machineId: string, params: Params, signal?: AbortSignal) =>
    get<Page<TimelineItem>>(`/operations/machines/${enc(machineId)}/timeline${query(params)}`, signal),

  users: {
    list: (params: Params, signal?: AbortSignal) =>
      get<Page<User>>(`/users${query(params)}`, signal),
    create: (body: { name: string; email: string; role: Role }) => send<User>("POST", "/users", body),
    update: (id: string, body: Partial<Pick<User, "name" | "email" | "role" | "active">>) =>
      send<User>("PATCH", `/users/${enc(id)}`, body),
  },

  alerts: {
    list: (params: Params, signal?: AbortSignal) =>
      get<Page<Alert>>(`/alerts${query(params)}`, signal),
    acknowledge: (id: string, note?: string) =>
      send<Alert>("POST", `/alerts/${enc(id)}/acknowledge`, { note: note || null }),
    resolve: (id: string, note?: string) =>
      send<Alert>("POST", `/alerts/${enc(id)}/resolve`, { note: note || null }),
    toIncident: (
      id: string,
      body: { incident_id?: string | null; title?: string | null; assignee_id?: string | null },
    ) => send<IncidentSummary>("POST", `/alerts/${enc(id)}/incident`, body),
    evaluate: () =>
      send<{ created: number; updated: number; resolved: number }>("POST", "/alerts/evaluate"),
  },

  incidents: {
    list: (params: Params, signal?: AbortSignal) =>
      get<Page<IncidentSummary>>(`/incidents${query(params)}`, signal),
    get: (id: string, signal?: AbortSignal) => get<IncidentDetail>(`/incidents/${enc(id)}`, signal),
    create: (body: {
      asset_id: string;
      title: string;
      description?: string;
      severity?: Severity | null;
      assignee_id?: string | null;
    }) => send<IncidentDetail>("POST", "/incidents", body),
    update: (id: string, body: { title?: string; description?: string; severity?: Severity }) =>
      send<IncidentDetail>("PATCH", `/incidents/${enc(id)}`, body),
    status: (
      id: string,
      body: { status: IncidentStatus; note?: string | null; root_cause?: string | null; resolution?: string | null },
    ) => send<IncidentDetail>("POST", `/incidents/${enc(id)}/status`, body),
    assign: (id: string, assignee_id: string | null, note?: string) =>
      send<IncidentDetail>("POST", `/incidents/${enc(id)}/assign`, { assignee_id, note: note || null }),
    note: (id: string, note: string) =>
      send<IncidentDetail>("POST", `/incidents/${enc(id)}/notes`, { note }),
  },

  workOrders: {
    list: (params: Params, signal?: AbortSignal) =>
      get<Page<WorkOrderSummary>>(`/work-orders${query(params)}`, signal),
    get: (id: string, signal?: AbortSignal) =>
      get<WorkOrderDetail>(`/work-orders/${enc(id)}`, signal),
    create: (body: {
      asset_id: string;
      title: string;
      issue: string;
      recommended_action: string;
      priority: Priority;
      due_at?: string | null;
      assignee_id?: string | null;
      incident_id?: string | null;
      prediction_id?: string | null;
      recommendation_key?: string | null;
      evidence?: Record<string, unknown>;
    }) => send<WorkOrderDetail>("POST", "/work-orders", body),
    update: (
      id: string,
      body: { title?: string; issue?: string; recommended_action?: string; priority?: Priority; due_at?: string | null },
    ) => send<WorkOrderDetail>("PATCH", `/work-orders/${enc(id)}`, body),
    status: (
      id: string,
      body: {
        status: WorkOrderStatus;
        note?: string | null;
        scheduled_for?: string | null;
        completion_notes?: string | null;
      },
    ) => send<WorkOrderDetail>("POST", `/work-orders/${enc(id)}/status`, body),
    assign: (id: string, assignee_id: string | null, note?: string) =>
      send<WorkOrderDetail>("POST", `/work-orders/${enc(id)}/assign`, { assignee_id, note: note || null }),
    note: (id: string, note: string) =>
      send<WorkOrderDetail>("POST", `/work-orders/${enc(id)}/notes`, { note }),
    recommendations: (machineId?: string, signal?: AbortSignal) =>
      get<MaintenanceRecommendation[]>(
        `/maintenance/recommendations${query({ machine_id: machineId })}`,
        signal,
      ),
  },

  notifications: {
    list: (params: Params, signal?: AbortSignal) =>
      get<Page<Notification>>(`/notifications${query(params)}`, signal),
    unread: (signal?: AbortSignal) =>
      get<{ unread: number; channels: string[] }>("/notifications/unread-count", signal),
    read: (id: string) => send<Notification>("POST", `/notifications/${enc(id)}/read`),
    readAll: () => send<{ unread: number }>("POST", "/notifications/read-all"),
  },

  audit: (params: Params, signal?: AbortSignal) =>
    get<Page<AuditEntry>>(`/audit${query(params)}`, signal),
};

// --- display -------------------------------------------------------------------------------

/** Reserved status palette (same hues as machine state), always shown with icon + label. */
export const SEVERITY_META: Record<Severity, { label: string; color: string; rank: number }> = {
  info: { label: "Info", color: "#7d879b", rank: 0 },
  warning: { label: "Warning", color: "#fab219", rank: 1 },
  high: { label: "High", color: "#ec835a", rank: 2 },
  critical: { label: "Critical", color: "#d03b3b", rank: 3 },
};

export const RULE_LABEL: Record<AlertRule, string> = {
  threshold: "Sensor limit",
  offline: "Offline",
  failure_risk: "Failure risk",
  health: "Wear / remaining life",
  anomaly: "Anomaly",
};

export const STATUS_LABEL: Record<string, string> = {
  active: "Active",
  acknowledged: "Acknowledged",
  resolved: "Resolved",
  open: "Open",
  investigating: "Investigating",
  closed: "Closed",
  pending: "Pending",
  scheduled: "Scheduled",
  in_progress: "In progress",
  completed: "Completed",
  cancelled: "Cancelled",
};

export const PRIORITY_LABEL: Record<Priority, string> = {
  low: "Low",
  medium: "Medium",
  high: "High",
  urgent: "Urgent",
};

export const ROLE_LABEL: Record<Role, string> = {
  operator: "Operator",
  technician: "Technician",
  engineer: "Engineer",
  manager: "Manager",
};

/** Next statuses the API accepts (mirrors app/operations/lifecycle.py). */
export const INCIDENT_NEXT: Record<IncidentStatus, IncidentStatus[]> = {
  open: ["acknowledged", "investigating", "resolved"],
  acknowledged: ["investigating", "resolved"],
  investigating: ["resolved"],
  resolved: ["closed", "investigating"],
  closed: [],
};

export const WORK_ORDER_NEXT: Record<WorkOrderStatus, WorkOrderStatus[]> = {
  pending: ["scheduled", "in_progress", "cancelled"],
  scheduled: ["pending", "in_progress", "cancelled"],
  in_progress: ["completed", "cancelled"],
  completed: [],
  cancelled: [],
};

export const ACTION_LABEL: Record<string, string> = {
  acknowledged: "Acknowledge",
  investigating: "Start investigating",
  resolved: "Resolve",
  closed: "Close",
  pending: "Unschedule",
  scheduled: "Schedule",
  in_progress: "Start work",
  completed: "Complete",
  cancelled: "Cancel",
};

/** "3 h 12 m", "45 s", "2 d 4 h". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "—";
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} m`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h} h ${m % 60} m`;
  return `${Math.floor(h / 24)} d ${h % 24} h`;
}

export const dateTime = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

export function formatDate(iso: string | null | undefined): string {
  return iso ? dateTime.format(new Date(iso)) : "—";
}

/** Value for <input type="datetime-local"> in local time. */
export function toLocalInput(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** <input type="datetime-local"> value (local time) to an ISO string, or null. */
export function fromLocalInput(value: string): string | null {
  if (!value) return null;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

export function eventText(e: TimelineEvent): string {
  switch (e.kind) {
    case "created":
      return "Created";
    case "status_changed":
      return `${STATUS_LABEL[e.from_status ?? ""] ?? e.from_status} → ${STATUS_LABEL[e.to_status ?? ""] ?? e.to_status}`;
    case "reopened":
      return "Reopened";
    case "assigned":
      return `Assigned to ${String(e.data.assignee ?? "someone")}`;
    case "unassigned":
      return "Unassigned";
    case "note":
      return "Note";
    case "alert_linked":
      return "Alert linked";
    case "alert_resolved":
      return "Linked alert cleared";
    case "work_order":
      return "Work order";
    case "updated":
      return `Updated ${Array.isArray(e.data.fields) ? (e.data.fields as string[]).join(", ") : ""}`;
    default:
      return e.kind;
  }
}
