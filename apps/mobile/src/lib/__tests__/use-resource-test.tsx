import AsyncStorage from '@react-native-async-storage/async-storage';
import { act, renderHook, waitFor } from '@testing-library/react-native';

import { cacheRead, cacheWrite } from '@/lib/cache';
import { useResource } from '@/lib/use-resource';
import { mockFetch } from '@/test-utils/fetch';

beforeEach(() => AsyncStorage.clear());

test('loads from the network', async () => {
  mockFetch({ '/machines': { status: 200, body: { n: 1 } } });
  const { result } = await renderHook(() => useResource<{ n: number }>('/machines'));
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.data).toEqual({ n: 1 });
  expect(result.current.stale).toBe(false);
});

test('offline: shows the cached copy, marked stale, with the network error', async () => {
  await cacheWrite('anonymous', '/machines?limit=100', { n: 7 });
  mockFetch({ '/machines': new TypeError('Network request failed') });
  const { result } = await renderHook(() => useResource<{ n: number }>('/machines', { query: { limit: 100 }, cache: true }));
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.data).toEqual({ n: 7 });
  expect(result.current.stale).toBe(true);
  expect(result.current.error).toBe('Cannot reach the server');
  expect(result.current.errorStatus).toBe(0);
});

test('a failed refresh keeps the data on screen and marks it stale', async () => {
  let fail = false;
  mockFetch({ '/alerts': () => (fail ? new TypeError('down') : { status: 200, body: { n: 1 } }) });
  const { result } = await renderHook(() => useResource<{ n: number }>('/alerts'));
  await waitFor(() => expect(result.current.data).toEqual({ n: 1 }));
  fail = true;
  await act(() => result.current.reload());
  expect(result.current.data).toEqual({ n: 1 });
  expect(result.current.stale).toBe(true);
});

test('a changed query starts over', async () => {
  const { calls } = mockFetch({ '/alerts': (c) => ({ status: 200, body: { url: c.url } }) });
  const { result, rerender } = await renderHook(({ s }: { s: string }) => useResource<{ url: string }>('/alerts', { query: { severity: s } }), {
    initialProps: { s: 'critical' },
  });
  await waitFor(() => expect(result.current.data?.url).toMatch(/critical/));
  await rerender({ s: 'info' });
  await waitFor(() => expect(result.current.data?.url).toMatch(/info/));
  expect(calls).toHaveLength(2);
});

test('a 404 or 403 drops the cached copy instead of showing it', async () => {
  await cacheWrite('anonymous', '/alerts/x', { n: 1 });
  mockFetch({ '/alerts/x': { status: 404, body: { detail: 'Alert not found' } } });
  const { result } = await renderHook(() => useResource<{ n: number }>('/alerts/x', { cache: true }));
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.data).toBeNull();
  expect(result.current.errorStatus).toBe(404);
  expect(await cacheRead('anonymous', '/alerts/x')).toBeNull();
});
