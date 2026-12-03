/**
 * Detail screens against a stubbed API: what each role may do, required fields, and how a
 * server refusal is shown. (Route files can't hold tests, so they live here.)
 */
import AsyncStorage from '@react-native-async-storage/async-storage';
import { fireEvent, render, screen, waitFor } from '@testing-library/react-native';

import AlertScreen from '@/app/alerts/[id]';
import IncidentScreen from '@/app/incidents/[id]';
import WorkOrderScreen from '@/app/work-orders/[id]';
import { ME, mockFetch } from '@/test-utils/fetch';

const ID = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';
const ASSET = 'cccccccc-bbbb-4ccc-8ddd-eeeeeeeeeeee';
let mockMe: typeof ME = ME;

jest.mock('expo-router', () => ({
  useLocalSearchParams: () => ({ id: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee' }),
  router: { push: jest.fn(), setParams: jest.fn() },
  Stack: { Screen: () => null },
}));
jest.mock('@/lib/auth', () => ({
  useMe: () => mockMe,
  useAuth: () => ({ state: { status: 'signed_in', verified: true } }),
  cacheScope: () => 'test',
}));
jest.mock('@/lib/live', () => ({ useLive: () => ({ status: 'live' }), useLiveEvent: () => {} }));

const alert = {
  id: ID,
  asset_id: ASSET,
  machine_tag: 'P-101',
  machine_name: 'Feed pump',
  rule: 'temperature_high',
  severity: 'critical',
  status: 'active',
  title: 'Bearing temperature above alarm limit',
  description: 'Temperature 96 °C exceeds the 90 °C alarm limit.',
  recommended_action: 'Check lubrication and cooling.',
  simulated: true,
  first_seen_at: '2026-12-03T10:00:00Z',
  last_seen_at: '2026-12-03T10:05:00Z',
  occurrences: 3,
  acknowledged_at: null,
  acknowledged_by: null,
  resolved_at: null,
  resolution: null,
  incident: null,
};

const user = { id: ME.user.id, name: 'Test Engineer', role: 'maintenance_engineer' };
const incident = {
  id: ID,
  number: 7,
  asset_id: ASSET,
  machine_tag: 'P-101',
  machine_name: 'Feed pump',
  title: 'Pump overheating',
  description: 'Opened from alert.',
  severity: 'critical',
  status: 'investigating',
  assignee: user,
  opened_at: '2026-12-03T10:06:00Z',
  resolved_at: null,
  alert_count: 1,
  root_cause: null,
  resolution: null,
  created_by: user,
  alerts: [],
  events: [{ id: 'e1', at: '2026-12-03T10:06:00Z', kind: 'status', actor: user, from_status: null, to_status: 'open', note: null }],
  work_orders: [],
};

const workOrder = {
  id: ID,
  number: 12,
  asset_id: ASSET,
  machine_tag: 'P-101',
  machine_name: 'Feed pump',
  title: 'Replace bearing',
  priority: 'high',
  status: 'in_progress',
  assignee: user,
  due_at: '2026-12-05T09:00:00Z',
  scheduled_for: null,
  completed_at: null,
  created_at: '2026-12-03T10:10:00Z',
  overdue: false,
  issue: 'Bearing wear.',
  recommended_action: 'Replace the drive-end bearing.',
  incident: null,
  started_at: '2026-12-03T11:00:00Z',
  completion_notes: null,
  events: [],
};

beforeEach(async () => {
  mockMe = ME;
  await AsyncStorage.clear();
});

test('a responder can acknowledge an alert', async () => {
  const { calls } = mockFetch({
    [`/alerts/${ID}`]: { status: 200, body: alert },
    [`POST /alerts/${ID}/acknowledge`]: { status: 200, body: { ...alert, status: 'acknowledged', acknowledged_at: '2026-12-03T10:07:00Z', acknowledged_by: user } },
  });
  await render(<AlertScreen />);
  expect(await screen.findByText('Check lubrication and cooling.')).toBeTruthy();
  await fireEvent.changeText(screen.getByLabelText('Note for this response'), 'On my way');
  await fireEvent.press(screen.getByLabelText('Acknowledge'));
  await waitFor(() => expect(screen.queryByLabelText('Acknowledge')).toBeNull());
  expect(calls.at(-1)).toMatchObject({ method: 'POST', body: { note: 'On my way' } });
  expect(screen.getByText('acknowledged')).toBeTruthy();
});

test('a viewer sees the alert but no response controls', async () => {
  mockMe = { ...ME, permissions: [], user: { ...ME.user, role: 'viewer', role_label: 'Viewer' } };
  mockFetch({ [`/alerts/${ID}`]: { status: 200, body: alert } });
  await render(<AlertScreen />);
  expect(await screen.findByText(/can view alerts but not respond/)).toBeTruthy();
  expect(screen.queryByLabelText('Acknowledge')).toBeNull();
  expect(screen.queryByLabelText('Open an incident')).toBeNull();
});

test('a server refusal is shown, not hidden', async () => {
  mockFetch({
    [`/alerts/${ID}`]: { status: 200, body: alert },
    [`POST /alerts/${ID}/acknowledge`]: { status: 403, body: { detail: 'Site PLT-B is archived' } },
  });
  await render(<AlertScreen />);
  await fireEvent.press(await screen.findByLabelText('Acknowledge'));
  expect(await screen.findByText('Site PLT-B is archived')).toBeTruthy();
});

test('an alert on a site the user cannot see reads as not found', async () => {
  mockFetch({ [`/alerts/${ID}`]: { status: 404, body: { detail: 'Alert not found' } } });
  await render(<AlertScreen />);
  expect(await screen.findByText(/not on one of your sites/)).toBeTruthy();
});

test('resolving an incident requires a resolution', async () => {
  const { calls } = mockFetch({
    [`/incidents/${ID}`]: { status: 200, body: incident },
    [`POST /incidents/${ID}/status`]: (c) => ({ status: 200, body: { ...incident, status: 'resolved', resolution: (c.body as { resolution: string }).resolution } }),
  });
  await render(<IncidentScreen />);
  await fireEvent.press(await screen.findByLabelText('Resolved'));
  const submit = screen.getByLabelText('Mark resolved');
  expect(submit).toBeDisabled();
  await fireEvent.changeText(screen.getByLabelText('Resolution'), 'Bearing replaced');
  expect(submit).not.toBeDisabled();
  await fireEvent.press(submit);
  await waitFor(() => expect(calls.at(-1)?.body).toEqual({ status: 'resolved', resolution: 'Bearing replaced' }));
});

test('investigation notes are posted', async () => {
  const { calls } = mockFetch({
    [`/incidents/${ID}`]: { status: 200, body: incident },
    [`POST /incidents/${ID}/notes`]: { status: 201, body: incident },
  });
  await render(<IncidentScreen />);
  await fireEvent.changeText(await screen.findByLabelText('Note'), 'Found metal shavings');
  await fireEvent.press(screen.getByLabelText('Add note'));
  await waitFor(() => expect(calls.at(-1)).toMatchObject({ path: `/incidents/${ID}/notes`, body: { note: 'Found metal shavings' } }));
});

test('completing a work order requires completion notes; operators cannot change status', async () => {
  const { calls } = mockFetch({
    [`/work-orders/${ID}`]: { status: 200, body: workOrder },
    [`POST /work-orders/${ID}/status`]: { status: 200, body: { ...workOrder, status: 'completed', completion_notes: 'Done' } },
  });
  await render(<WorkOrderScreen />);
  expect(await screen.findByText('Replace the drive-end bearing.')).toBeTruthy();
  await fireEvent.press(screen.getByLabelText('Completed'));
  expect(screen.getByLabelText('Mark completed')).toBeDisabled();
  await fireEvent.changeText(screen.getByLabelText('Completion notes'), 'Done');
  await fireEvent.press(screen.getByLabelText('Mark completed'));
  await waitFor(() => expect(calls.at(-1)?.body).toEqual({ status: 'completed', completion_notes: 'Done' }));
});

test('an operator sees the work order read-only', async () => {
  mockMe = { ...ME, permissions: ['alerts.respond', 'notes.add'], user: { ...ME.user, role: 'operator', role_label: 'Operator' } };
  mockFetch({ [`/work-orders/${ID}`]: { status: 200, body: workOrder } });
  await render(<WorkOrderScreen />);
  expect(await screen.findByText(/cannot change work-order status/)).toBeTruthy();
  expect(screen.queryByLabelText('Completed')).toBeNull();
  expect(screen.getByLabelText('Add note')).toBeTruthy();
});
