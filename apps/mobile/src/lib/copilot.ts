/** Helpers for the Copilot screen: page context from route params, and links for its sources. */
import type { CopilotContext, CopilotSource } from '@/lib/types';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const KEYS = ['machine_id', 'alert_id', 'incident_id', 'work_order_id', 'site_id'] as const;

/** The context a screen passed (only well-formed ids), and which page it came from. */
export function contextFromParams(params: Record<string, string | string[] | undefined>): CopilotContext | null {
  const ctx: CopilotContext = {};
  for (const key of KEYS) {
    const v = params[key];
    if (typeof v === 'string' && UUID.test(v)) ctx[key] = v;
  }
  if (!Object.keys(ctx).length) return null;
  ctx.page = ctx.alert_id
    ? 'alert'
    : ctx.incident_id
      ? 'incident'
      : ctx.work_order_id
        ? 'maintenance'
        : ctx.machine_id
          ? 'machine'
          : 'site';
  return ctx;
}

/** Suggested first questions for the context. */
export function suggestions(ctx: CopilotContext | null): string[] {
  if (ctx?.alert_id) return ['Why did this alert fire?', 'What should I check first?', 'Has this happened before on this machine?'];
  if (ctx?.incident_id) return ['Summarise this incident', 'What is the likely root cause?', 'What maintenance is open for this machine?'];
  if (ctx?.work_order_id) return ['What does this work order involve?', 'What is the recent condition of this machine?'];
  if (ctx?.machine_id) return ['How is this machine doing?', 'Why is the failure risk at this level?', 'Show the temperature over the last 24 hours'];
  return ['Which machines need attention now?', 'What critical alerts are active?', 'Which work orders are overdue?'];
}

const ROUTES: [RegExp, string][] = [
  [/^\/machines\/([0-9a-f-]{36})/i, '/machines/'],
  [/^\/alerts\/([0-9a-f-]{36})/i, '/alerts/'],
  [/^\/incidents\/([0-9a-f-]{36})/i, '/incidents/'],
  [/^\/(?:work-orders|maintenance\/work-orders)\/([0-9a-f-]{36})/i, '/work-orders/'],
];
const BY_TYPE: Record<string, string> = {
  machine: '/machines/',
  alert: '/alerts/',
  incident: '/incidents/',
  work_order: '/work-orders/',
};

/** The app screen for a source, or null when the app has no screen for that record. */
export function routeForSource(source: CopilotSource): string | null {
  if (source.link) {
    for (const [re, prefix] of ROUTES) {
      const m = re.exec(source.link);
      if (m && UUID.test(m[1])) return prefix + m[1];
    }
  }
  const prefix = BY_TYPE[source.type];
  return prefix && UUID.test(source.id) ? prefix + source.id : null;
}
