/**
 * Response shapes of the IndustrialTwin AI API used by the app. They mirror the Pydantic
 * schemas in services/api/app/schemas/ (only the fields the app reads are listed).
 */

export type Page<T> = { items: T[]; total: number; limit: number; offset: number };

export type Role = 'org_admin' | 'site_manager' | 'maintenance_engineer' | 'operator' | 'viewer';

export type SiteAccess = { id: string; code: string; name: string; archived: boolean };

export type Me = {
  user: { id: string; name: string; email: string; role: Role; role_label: string };
  organization: { id: string; slug: string; name: string };
  permissions: string[];
  all_sites: boolean;
  sites: SiteAccess[];
  is_platform_org: boolean;
};

export type LoginResult = Me & { token: string | null; expires_at: string };

export type UserRef = { id: string; name: string; role: Role };

export type MachineState = 'normal' | 'degraded' | 'warning' | 'critical' | 'offline';

export const METRICS = [
  'temperature_c',
  'vibration_mm_s',
  'pressure_bar',
  'current_a',
  'power_kw',
  'rpm',
  'utilization_pct',
] as const;
export type MetricKey = (typeof METRICS)[number];
export type Metrics = Partial<Record<MetricKey, number | null>>;

export type MachineSummary = {
  id: string;
  machine_id: string;
  factory_id: string;
  name: string;
  machine_type: string;
  lifecycle_status: string;
  state: MachineState;
  reasons: string[];
  state_since: string | null;
  last_reading_at: string | null;
  latest: { time: string; metrics: Metrics; sim_health?: number | null } | null;
};

export type Limits = Partial<
  Record<
    MetricKey,
    { warn_low?: number | null; alarm_low?: number | null; warn_high?: number | null; alarm_high?: number | null }
  >
>;

export type MachineDetail = MachineSummary & {
  manufacturer: string | null;
  model: string | null;
  rated_power_kw: number | null;
  rated_speed_rpm: number | null;
  limits: Limits;
};

export type Reading = { time: string; state?: string | null } & Metrics;

export type ReadingSeries = {
  id: string;
  machine_id: string;
  start: string;
  end: string;
  bucket_s: number | null;
  count: number;
  truncated: boolean;
  readings: Reading[];
};

export type Prediction = {
  id: string;
  machine_id: string;
  machine_tag: string | null;
  created_at: string;
  degradation: number;
  failure_risk: number;
  failure_risk_level: 'low' | 'elevated' | 'high';
  rul_hours: number | null;
  rul_capped: boolean;
  confidence: 'high' | 'medium' | 'low';
};

export type MachineHealth = {
  machine_id: string;
  machine_tag: string;
  health_score: number;
  status: 'healthy' | 'watch' | 'maintenance_soon' | 'maintenance_now';
  summary: string;
  prediction: Prediction;
  stale: boolean;
};

export type AnomalyEpisode = {
  id: string;
  machine_id: string;
  started_at: string;
  last_seen_at: string;
  ended_at: string | null;
  severity: 'normal' | 'warning' | 'critical';
  status: string;
  category: string;
  reasons: string[];
  contributions: { sensor: string; share: number }[];
};

export type MachineAnomalies = { latest: unknown | null; episodes: AnomalyEpisode[] };

export type AlertSeverity = 'info' | 'warning' | 'high' | 'critical';
export type AlertStatus = 'active' | 'acknowledged' | 'resolved';

export type Alert = {
  id: string;
  asset_id: string;
  machine_tag: string;
  machine_name: string;
  rule: string;
  severity: AlertSeverity;
  status: AlertStatus;
  title: string;
  description: string;
  recommended_action: string;
  simulated: boolean;
  first_seen_at: string;
  last_seen_at: string;
  occurrences: number;
  acknowledged_at: string | null;
  acknowledged_by: UserRef | null;
  resolved_at: string | null;
  resolution: string | null;
  incident: { id: string; number: number; status: string } | null;
};

export type IncidentStatus = 'open' | 'acknowledged' | 'investigating' | 'resolved' | 'closed';

export type IncidentSummary = {
  id: string;
  number: number;
  asset_id: string;
  machine_tag: string;
  title: string;
  severity: AlertSeverity;
  status: IncidentStatus;
  assignee: UserRef | null;
  opened_at: string;
  resolved_at: string | null;
  alert_count: number;
};

export type TimelineEvent = {
  id: string;
  at: string;
  kind: string;
  actor: UserRef | null;
  from_status: string | null;
  to_status: string | null;
  note: string | null;
};

export type IncidentDetail = IncidentSummary & {
  description: string;
  root_cause: string | null;
  resolution: string | null;
  machine_name: string;
  created_by: UserRef | null;
  alerts: Alert[];
  events: TimelineEvent[];
  work_orders: { id: string; number: number; title: string; status: string; priority: string }[];
};

export type WorkOrderStatus = 'pending' | 'scheduled' | 'in_progress' | 'completed' | 'cancelled';
export type Priority = 'low' | 'medium' | 'high' | 'urgent';

export type WorkOrderSummary = {
  id: string;
  number: number;
  asset_id: string;
  machine_tag: string;
  title: string;
  priority: Priority;
  status: WorkOrderStatus;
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
  incident: { id: string; number: number; status: string } | null;
  started_at: string | null;
  completion_notes: string | null;
  events: TimelineEvent[];
};

export type OperationsSummary = {
  active_alerts: Record<string, number>;
  active_alerts_total: number;
  unacknowledged_alerts: number;
  open_incidents: Record<string, number>;
  open_incidents_total: number;
  unresolved_critical: number;
  work_orders: Record<string, number>;
  overdue_work_orders: number;
  simulated: boolean;
};

export type DashboardOverview = {
  generated_at: string;
  total_machines: number;
  operational_machines: number;
  warning_machines: number;
  critical_machines: number;
  states: Record<MachineState, number>;
  average_temperature_c: number | null;
  total_power_kw: number | null;
};

export type TimelineItem = {
  at: string;
  kind: string;
  title: string;
  detail: string | null;
  severity: string | null;
  status: string | null;
  entity_type: 'alert' | 'incident' | 'work_order';
  entity_id: string;
};

export type NotificationItem = {
  id: string;
  created_at: string;
  kind: string;
  severity: AlertSeverity;
  title: string;
  body: string;
  entity_type: 'alert' | 'incident' | 'work_order' | null;
  entity_id: string | null;
  read_at: string | null;
};

export type CopilotSource = { type: string; id: string; label: string; link?: string | null; at?: string | null };

export type CopilotMessage = {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  created_at: string;
  mode: 'model' | 'grounded' | 'error' | null;
  sources: CopilotSource[];
  chart: { kind: 'line' | 'bar'; title: string; unit: string; rows: { x: string; value: number | null }[] } | null;
  warnings: string[];
  error: string | null;
  withheld: boolean;
};

export type Conversation = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  messages: number;
  context?: Record<string, unknown>;
  last_message_at?: string | null;
};

export type CopilotStatus = {
  enabled: boolean;
  configured: boolean;
  mode: 'model' | 'grounded';
  requests_per_minute: number;
};

export type ConversationDetail = Conversation & { message_list: CopilotMessage[] };

export type CopilotExchange = {
  conversation: Conversation;
  user_message: CopilotMessage | null;
  assistant_message: CopilotMessage;
};

export type CopilotContext = {
  machine_id?: string;
  site_id?: string;
  incident_id?: string;
  alert_id?: string;
  work_order_id?: string;
  page?: 'machine' | 'site' | 'fleet' | 'alert' | 'incident' | 'maintenance';
};

export type OpsPeriod = {
  start: string;
  end: string;
  availability_pct: number | null;
  utilization_pct: number | null;
  avg_health_pct: number | null;
  failures: number;
};

export type OperationsReport = { series: OpsPeriod[]; assumptions: string[] };
