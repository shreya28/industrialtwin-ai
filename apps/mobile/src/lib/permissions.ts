/**
 * Client-side permission checks, mirroring `can()` in apps/web/src/lib/auth.ts. They only hide
 * or disable controls: the API enforces every permission again and the app shows its 403.
 */
import type { Me } from '@/lib/types';

export type Permission =
  | 'alerts.respond'
  | 'incidents.create'
  | 'incidents.manage'
  | 'incidents.assign'
  | 'notes.add'
  | 'work_orders.manage'
  | 'work_orders.assign'
  | 'org.manage'
  | 'platform.control';

const ORG_WIDE: ReadonlySet<string> = new Set([
  'org.manage',
  'users.manage_all',
  'platform.control',
  'integrations.manage',
]);

type SiteRef = { id?: string | null; code?: string | null } | null | undefined;

function findSite(me: Me, site: SiteRef) {
  if (!site) return undefined;
  return me.sites.find((s) => (site.id && s.id === site.id) || (site.code && s.code === site.code));
}

/** Whether `me` holds `permission` (on `site`, when given). */
export function can(me: Me | null, permission: Permission, site?: SiteRef): boolean {
  if (!me || !me.permissions.includes(permission)) return false;
  if (permission === 'platform.control') return me.is_platform_org;
  if (ORG_WIDE.has(permission) || !site || (!site.id && !site.code)) return true;
  return me.all_sites || findSite(me, site) !== undefined;
}

/** Archived sites are read-only. Unknown sites are left to the server to decide. */
export function writable(me: Me | null, site?: SiteRef): boolean {
  if (!me) return false;
  return !findSite(me, site)?.archived;
}

/** Allowed next statuses — mirrors services/api/app/operations/lifecycle.py. */
export const INCIDENT_TRANSITIONS: Record<string, string[]> = {
  open: ['acknowledged', 'investigating', 'resolved'],
  acknowledged: ['investigating', 'resolved'],
  investigating: ['resolved'],
  resolved: ['closed', 'investigating'],
  closed: [],
};

export const WORK_ORDER_TRANSITIONS: Record<string, string[]> = {
  pending: ['scheduled', 'in_progress', 'cancelled'],
  scheduled: ['pending', 'in_progress', 'cancelled'],
  in_progress: ['completed', 'cancelled'],
  completed: [],
  cancelled: [],
};
