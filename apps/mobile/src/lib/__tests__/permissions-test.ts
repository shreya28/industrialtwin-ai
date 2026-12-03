import { can, INCIDENT_TRANSITIONS, WORK_ORDER_TRANSITIONS, writable } from '@/lib/permissions';
import type { Me } from '@/lib/types';
import { ME } from '@/test-utils/fetch';

const me = ME as unknown as Me;
const viewer = { ...me, permissions: [] } as Me;

test('role permissions', () => {
  expect(can(me, 'alerts.respond')).toBe(true);
  expect(can(me, 'work_orders.assign')).toBe(false);
  expect(can(viewer, 'alerts.respond')).toBe(false);
  expect(can(null, 'alerts.respond')).toBe(false);
});

test('site-scoped permissions need access to that site', () => {
  expect(can(me, 'incidents.manage', { code: 'PLT-A' })).toBe(true);
  expect(can(me, 'incidents.manage', { id: '99999999-9999-4999-8999-999999999999' })).toBe(false);
  expect(can({ ...me, all_sites: true }, 'incidents.manage', { code: 'OTHER' })).toBe(true);
});

test('archived sites are read-only; unknown sites are left to the server', () => {
  expect(writable(me, { code: 'PLT-A' })).toBe(true);
  expect(writable(me, { code: 'PLT-B' })).toBe(false);
  expect(writable(me, { code: 'UNKNOWN' })).toBe(true);
});

test('transitions mirror the API lifecycle', () => {
  expect(INCIDENT_TRANSITIONS.closed).toEqual([]);
  expect(INCIDENT_TRANSITIONS.resolved).toContain('investigating');
  expect(WORK_ORDER_TRANSITIONS.in_progress).toEqual(['completed', 'cancelled']);
  expect(WORK_ORDER_TRANSITIONS.completed).toEqual([]);
});
