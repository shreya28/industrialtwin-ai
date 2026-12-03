// Milestone 8: sign-in, roles and permissions, organization, sites, members, audit, fleet.
// Types mirror services/api/app/schemas/{auth,site,fleet}.py and app/auth/permissions.py.

import { request, type Page } from "@/lib/api";
import { query, type AuditEntry } from "@/lib/operations";

export const ROLES = [
  "org_admin",
  "site_manager",
  "maintenance_engineer",
  "operator",
  "viewer",
] as const;
export type Role = (typeof ROLES)[number];

export const ROLE_LABEL: Record<Role, string> = {
  org_admin: "Organization admin",
  site_manager: "Site manager",
  maintenance_engineer: "Maintenance engineer",
  operator: "Operator",
  viewer: "Viewer",
};

export const PERMISSIONS = [
  "org.manage",
  "users.manage_all",
  "platform.control",
  "site.view",
  "site.edit",
  "machines.configure",
  "alerts.respond",
  "incidents.create",
  "incidents.manage",
  "incidents.assign",
  "notes.add",
  "work_orders.manage",
  "work_orders.assign",
  "users.invite",
  "audit.read",
  "simulations.run",
  "recommendations.manage",
  "integrations.manage",
  "integrations.view",
] as const;
export type Permission = (typeof PERMISSIONS)[number];

/** Plain-language meaning of each permission, for the roles table and access-denied states. */
export const PERMISSION_LABEL: Record<Permission, string> = {
  "org.manage": "Manage organization settings and sites",
  "users.manage_all": "Manage everyone in the organization",
  "platform.control": "Run the simulator, model registry and prediction jobs",
  "site.view": "View machines, telemetry, alerts and history",
  "site.edit": "Edit site details",
  "machines.configure": "Add and configure machines and sensors",
  "alerts.respond": "Acknowledge and resolve alerts",
  "incidents.create": "Open incidents",
  "incidents.manage": "Work incidents (status, details, links)",
  "incidents.assign": "Assign incidents to others",
  "notes.add": "Add notes to incidents and work orders",
  "work_orders.manage": "Create and work maintenance orders",
  "work_orders.assign": "Assign maintenance to others",
  "users.invite": "Invite and manage people with lower roles on own sites",
  "audit.read": "Read the audit log",
  "simulations.run": "Run what-if simulations and save runs",
  "recommendations.manage": "Accept, reject and complete analytics recommendations",
  "integrations.manage": "Manage integrations, API keys, webhooks and CSV imports",
  "integrations.view": "View integration status for assigned sites",
};

export type SiteAccess = {
  id: string;
  code: string;
  name: string;
  archived: boolean;
};

export type Me = {
  user: {
    id: string;
    name: string;
    email: string;
    role: Role;
    role_label: string;
  };
  organization: { id: string; slug: string; name: string };
  permissions: Permission[];
  all_sites: boolean;
  sites: SiteAccess[];
  is_platform_org: boolean;
};

export type RolesInfo = {
  roles: {
    role: Role;
    label: string;
    rank: number;
    permissions: Permission[];
  }[];
  permissions: { permission: Permission; organization_wide: boolean }[];
};

export type MemberStatus = "invited" | "active" | "deactivated";

export type Member = {
  id: string;
  name: string;
  email: string;
  role: Role;
  role_label: string;
  status: MemberStatus;
  site_ids: string[];
  all_sites: boolean;
  last_login_at: string | null;
  created_at: string;
  invitation_expires_at: string | null;
  can_manage: boolean;
};

export type InviteResult = {
  user: Member;
  invitation_url: string;
  expires_at: string;
};

export type InvitationPreview = {
  email: string;
  name: string;
  organization: string;
  role: Role;
  role_label: string;
  expires_at: string;
};

export type Site = {
  id: string;
  organization_id: string;
  code: string;
  name: string;
  location: string | null;
  timezone: string;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
};

export type FleetSite = {
  site_id: string;
  code: string;
  name: string;
  archived: boolean;
  machines: number;
  machines_by_state: Record<string, number>;
  health: {
    mean_health_pct: number | null;
    min_health_pct: number | null;
    machines_with_prediction: number;
  };
  risk: {
    max_failure_risk: number | null;
    machines_high_risk: number;
    riskiest_machine: string | null;
  };
  energy: {
    energy_kwh: number | null;
    utilization_pct: number | null;
    coverage_pct: number | null;
    machines_reporting: number;
  };
  active_alerts: Record<string, number>;
  active_alerts_total: number;
  open_incidents: number;
  pending_work_orders: number;
  overdue_work_orders: number;
  alerts_raised: number;
  incidents_opened: number;
  work_orders_completed: number;
  data_source: "simulated" | "real" | "mixed" | "none";
};

export type FleetOverview = {
  generated_at: string;
  start: string;
  end: string;
  totals: {
    sites: number;
    machines: number;
    machines_by_state: Record<string, number>;
    active_alerts: number;
    critical_alerts: number;
    open_incidents: number;
    pending_work_orders: number;
    overdue_work_orders: number;
    energy_kwh: number | null;
  };
  sites: FleetSite[];
  risk_ranking: string[];
  unavailable: { metric: string; reason: string }[];
  notes: string[];
};

export type AuditRecord = AuditEntry & {
  organization_id: string | null;
  site_id: string | null;
  site_code: string | null;
};

// --- permission checks (display only; the API enforces them) --------------------------------

const ORG_WIDE: ReadonlySet<Permission> = new Set([
  "org.manage",
  "users.manage_all",
  "platform.control",
  "integrations.manage",
]);

/** Whether `me` may do `permission`, optionally on one site. Mirrors app/api/access.py. */
export function can(
  me: Me | null,
  permission: Permission,
  siteId?: string | null,
): boolean {
  if (!me || !me.permissions.includes(permission)) return false;
  if (permission === "platform.control") return me.is_platform_org;
  if (ORG_WIDE.has(permission) || !siteId) return true;
  return me.sites.some((s) => s.id === siteId);
}

/** Whether a site accepts changes (archived sites are read-only). */
export function writable(
  me: Me | null,
  siteId: string | null | undefined,
): boolean {
  if (!me || !siteId) return true;
  return !me.sites.find((s) => s.id === siteId)?.archived;
}

/** Roles `me` may give: admins any; others (with users.invite) only lower ranks. */
export function grantableRoles(me: Me | null): Role[] {
  if (!me) return [];
  if (me.user.role === "org_admin") return [...ROLES];
  if (!me.permissions.includes("users.invite")) return [];
  const rank = ROLES.indexOf(me.user.role);
  return ROLES.filter((_, i) => i > rank);
}

/** Only `next` paths inside the app are followed after sign-in (no open redirects). */
export function safeNext(next: string | null | undefined): string {
  if (
    !next ||
    !next.startsWith("/") ||
    next.startsWith("//") ||
    next.startsWith("/\\")
  )
    return "/";
  return next;
}

// --- client --------------------------------------------------------------------------------

const V1 = "/api/v1";
const enc = encodeURIComponent;
type Params = Parameters<typeof query>[0];
const get = <T>(path: string, signal?: AbortSignal) =>
  request<T>(`${V1}${path}`, { signal });
const send = <T>(
  method: "POST" | "PATCH" | "DELETE",
  path: string,
  body?: unknown,
) =>
  request<T>(`${V1}${path}`, {
    method,
    headers:
      body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const authApi = {
  me: (signal?: AbortSignal) => get<Me>("/auth/me", signal),
  login: (email: string, password: string) =>
    send<Me & { expires_at: string }>("POST", "/auth/login", {
      email,
      password,
    }),
  logout: () => send<null>("POST", "/auth/logout"),
  roles: (signal?: AbortSignal) => get<RolesInfo>("/auth/roles", signal),
  changePassword: (current_password: string, new_password: string) =>
    send<null>("POST", "/auth/password", { current_password, new_password }),
  invitation: (token: string, signal?: AbortSignal) =>
    get<InvitationPreview>(`/auth/invitations/${enc(token)}`, signal),
  acceptInvitation: (body: {
    token: string;
    password: string;
    name?: string | null;
  }) => send<Me>("POST", "/auth/invitations/accept", body),
};

export const orgApi = {
  get: (signal?: AbortSignal) =>
    get<Me["organization"]>("/organization", signal),
  update: (name: string) =>
    send<Me["organization"]>("PATCH", "/organization", { name }),
  sites: {
    list: (params: Params, signal?: AbortSignal) =>
      get<Page<Site>>(`/sites${query(params)}`, signal),
    create: (body: {
      code: string;
      name: string;
      location?: string | null;
      timezone: string;
    }) => send<Site>("POST", "/sites", body),
    update: (
      id: string,
      body: Partial<Pick<Site, "code" | "name" | "location" | "timezone">>,
    ) => send<Site>("PATCH", `/sites/${enc(id)}`, body),
    archive: (id: string) => send<Site>("POST", `/sites/${enc(id)}/archive`),
    restore: (id: string) => send<Site>("POST", `/sites/${enc(id)}/restore`),
  },
  members: {
    list: (params: Params, signal?: AbortSignal) =>
      get<Page<Member>>(`/users${query(params)}`, signal),
    invite: (body: {
      name: string;
      email: string;
      role: Role;
      site_ids: string[];
    }) => send<InviteResult>("POST", "/users/invitations", body),
    reissue: (id: string) =>
      send<InviteResult>("POST", `/users/${enc(id)}/invitation`),
    revoke: (id: string) =>
      send<null>("DELETE", `/users/${enc(id)}/invitation`),
    update: (
      id: string,
      body: Partial<{
        name: string;
        role: Role;
        active: boolean;
        site_ids: string[];
      }>,
    ) => send<Member>("PATCH", `/users/${enc(id)}`, body),
  },
  audit: (params: Params, signal?: AbortSignal) =>
    get<Page<AuditRecord>>(`/audit${query(params)}`, signal),
  fleet: (params: Params, signal?: AbortSignal) =>
    get<FleetOverview>(`/fleet/overview${query(params)}`, signal),
};
