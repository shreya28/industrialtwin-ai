import * as Notifications from 'expo-notifications';

import { configureApi } from '@/lib/api';
import { registerForPush, routeForNotification, unregisterPush } from '@/lib/push';
import { mockFetch } from '@/test-utils/fetch';

const ID = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';

beforeEach(() => {
  configureApi({ getToken: () => 'tok', onUnauthorized: () => {} });
  delete process.env.EXPO_PUBLIC_EAS_PROJECT_ID;
});

test('notification taps route by entity, with ids validated', () => {
  expect(routeForNotification({ entity_type: 'alert', entity_id: ID })).toBe(`/alerts/${ID}`);
  expect(routeForNotification({ entity_type: 'incident', entity_id: ID })).toBe(`/incidents/${ID}`);
  expect(routeForNotification({ entity_type: 'work_order', entity_id: ID })).toBe(`/work-orders/${ID}`);
  expect(routeForNotification({ entity_type: 'incident', entity_id: '../x' })).toBe('/notifications');
  expect(routeForNotification(null)).toBe('/notifications');
});

test('without an EAS project id the app says push is not configured', async () => {
  const { calls } = mockFetch({});
  await expect(registerForPush(true)).resolves.toMatchObject({ state: 'not_configured' });
  expect(calls).toHaveLength(0);
});

test('registers the Expo token with the API and unregisters on sign-out', async () => {
  process.env.EXPO_PUBLIC_EAS_PROJECT_ID = 'test-project';
  const { calls } = mockFetch({
    'POST /notifications/devices': { status: 200, body: { device: { token_hint: '…0001' }, push_enabled: true } },
    'POST /notifications/devices/unregister': { status: 204 },
  });
  await expect(registerForPush(true)).resolves.toEqual({ state: 'registered', serverEnabled: true, tokenHint: '…0001' });
  expect(Notifications.getExpoPushTokenAsync).toHaveBeenCalledWith({ projectId: 'test-project' });
  expect(calls[0].body).toMatchObject({ token: 'ExponentPushToken[test-token-0001]', platform: 'ios' });
  await unregisterPush();
  expect(calls[1]).toMatchObject({ path: '/notifications/devices/unregister', body: { token: 'ExponentPushToken[test-token-0001]' } });
});

test('denied permission is reported, not registered', async () => {
  process.env.EXPO_PUBLIC_EAS_PROJECT_ID = 'test-project';
  const { calls } = mockFetch({});
  jest.mocked(Notifications.getPermissionsAsync).mockResolvedValueOnce({ status: 'denied' } as never);
  jest.mocked(Notifications.requestPermissionsAsync).mockResolvedValueOnce({ status: 'denied' } as never);
  await expect(registerForPush(true)).resolves.toMatchObject({ state: 'denied' });
  expect(calls).toHaveLength(0);
});
