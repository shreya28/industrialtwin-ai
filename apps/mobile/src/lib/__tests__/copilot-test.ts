import { contextFromParams, routeForSource, suggestions } from '@/lib/copilot';

const ID = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';

test('context keeps only well-formed ids and picks the page', () => {
  expect(contextFromParams({})).toBeNull();
  expect(contextFromParams({ machine_id: 'not-an-id' })).toBeNull();
  expect(contextFromParams({ machine_id: ID })).toEqual({ machine_id: ID, page: 'machine' });
  expect(contextFromParams({ machine_id: ID, alert_id: ID })?.page).toBe('alert');
  expect(contextFromParams({ work_order_id: ID })?.page).toBe('maintenance');
});

test('suggestions depend on context', () => {
  expect(suggestions(null)[0]).toMatch(/attention/);
  expect(suggestions({ alert_id: ID })[0]).toMatch(/alert/);
});

test('sources open the matching app screen, or nothing', () => {
  expect(routeForSource({ type: 'machine', id: ID, label: 'M' })).toBe(`/machines/${ID}`);
  expect(routeForSource({ type: 'x', id: 'y', label: 'W', link: `/work-orders/${ID}` })).toBe(`/work-orders/${ID}`);
  expect(routeForSource({ type: 'alert', id: ID, label: 'A', link: '/alerts?x=1' })).toBe(`/alerts/${ID}`);
  expect(routeForSource({ type: 'analytics', id: 'fleet', label: 'Fleet', link: '/analytics' })).toBeNull();
  expect(routeForSource({ type: 'incident', id: '../../etc', label: 'bad' })).toBeNull();
});
