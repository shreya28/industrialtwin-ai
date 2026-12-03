import { api, ApiError, buildQuery, configureApi, errorMessage } from '@/lib/api';
import { mockFetch } from '@/test-utils/fetch';

afterEach(() => {
  configureApi({ getToken: () => null, onUnauthorized: () => {} });
  jest.useRealTimers();
});

test('buildQuery repeats arrays and skips empty values', () => {
  expect(buildQuery({ status: ['active', 'acknowledged'], site_id: null, q: '', limit: 50, open: false })).toBe(
    '?status=active&status=acknowledged&limit=50&open=false',
  );
  expect(buildQuery()).toBe('');
  expect(buildQuery({ q: 'a b&c' })).toBe('?q=a%20b%26c');
});

test('errorMessage prefers the API detail', () => {
  expect(errorMessage(409, { detail: 'alert is resolved' })).toBe('alert is resolved');
  expect(errorMessage(422, { detail: [{ msg: 'Field required' }] })).toBe('Field required');
  expect(errorMessage(403, null)).toBe('Your role does not allow this');
  expect(errorMessage(503, null)).toMatch(/server/);
});

test('sends the bearer token, JSON body and no cookies', async () => {
  const { calls, fn } = mockFetch({ 'POST /alerts/x/acknowledge': { status: 200, body: { ok: true } } });
  configureApi({ getToken: () => 'tok-123', onUnauthorized: () => {} }); // gitleaks:allow
  await expect(api('/alerts/x/acknowledge', { method: 'POST', body: { note: 'n' } })).resolves.toEqual({ ok: true });
  expect(calls[0].headers.Authorization).toBe('Bearer tok-123');
  expect(calls[0].body).toEqual({ note: 'n' });
  expect(fn.mock.calls[0][1]).toMatchObject({ credentials: 'omit' });
});

test('a 401 with a session signs out; a failed login does not', async () => {
  mockFetch({ '/alerts': { status: 401, body: { detail: 'Session expired or revoked; sign in again' } }, 'POST /auth/login': { status: 401, body: { detail: 'Invalid email or password' } } });
  const onUnauthorized = jest.fn();
  configureApi({ getToken: () => 'tok', onUnauthorized });
  await expect(api('/alerts')).rejects.toMatchObject({ status: 401 });
  expect(onUnauthorized).toHaveBeenCalledTimes(1);
  await expect(api('/auth/login', { method: 'POST', body: {} })).rejects.toThrow('Invalid email or password');
  expect(onUnauthorized).toHaveBeenCalledTimes(1);
});

test('403 surfaces the server reason and is not a sign-out', async () => {
  mockFetch({ 'POST /work-orders/w/status': { status: 403, body: { detail: 'Missing permission work_orders.manage' } } });
  const onUnauthorized = jest.fn();
  configureApi({ getToken: () => 'tok', onUnauthorized });
  await expect(api('/work-orders/w/status', { method: 'POST', body: {} })).rejects.toThrow('Missing permission');
  expect(onUnauthorized).not.toHaveBeenCalled();
});

test('network failure and timeout become status 0', async () => {
  mockFetch({ '/machines': new TypeError('Network request failed') });
  const err = (await api('/machines').catch((e: unknown) => e)) as ApiError;
  expect(err).toBeInstanceOf(ApiError);
  expect(err.network).toBe(true);
  expect(err.message).toBe('Cannot reach the server');

  (globalThis as { fetch: unknown }).fetch = jest.fn(
    (_url: string, init: RequestInit) =>
      new Promise((_resolve, reject) => init.signal?.addEventListener('abort', () => reject(new Error('aborted')))),
  );
  const slow = (await api('/machines', { timeoutMs: 20 }).catch((e: unknown) => e)) as ApiError;
  expect(slow.network).toBe(true);
  expect(slow.message).toMatch(/too long/);
});
