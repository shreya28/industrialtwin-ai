import AsyncStorage from '@react-native-async-storage/async-storage';
import { act, render, waitFor } from '@testing-library/react-native';
import * as SecureStore from 'expo-secure-store';
import { useEffect } from 'react';
import { Text } from 'react-native';

import { api } from '@/lib/api';
import { AuthProvider, useAuth } from '@/lib/auth';
import { cacheRead, cacheWrite } from '@/lib/cache';
import { ME, mockFetch } from '@/test-utils/fetch';

const store = (SecureStore as unknown as { __store: Map<string, string> }).__store;
let auth: ReturnType<typeof useAuth>;

function Probe() {
  const value = useAuth();
  useEffect(() => {
    auth = value;
  });
  const s = value.state;
  return <Text testID="state">{s.status === 'signed_in' ? `in:${s.verified ? 'verified' : 'offline'}` : s.status === 'signed_out' ? `out:${s.reason ?? ''}` : 'loading'}</Text>;
}

async function mount() {
  const screen = await render(
    <AuthProvider>
      <Probe />
    </AuthProvider>,
  );
  await waitFor(() => expect(screen.getByTestId('state')).not.toHaveTextContent('loading'));
  return screen;
}

const FUTURE = () => String(Date.now() + 3600_000);

beforeEach(async () => {
  store.clear();
  await AsyncStorage.clear();
  jest.useRealTimers();
});

test('starts signed out without a stored session', async () => {
  mockFetch({});
  const screen = await mount();
  expect(screen.getByTestId('state')).toHaveTextContent('out:');
});

test('sign-in keeps the token in secure storage and uses it as a Bearer token', async () => {
  const { calls } = mockFetch({
    'POST /auth/login': { status: 200, body: { ...ME, token: 'session-token-1', expires_at: new Date(Date.now() + 3600_000).toISOString() } }, // gitleaks:allow
    '/alerts': { status: 200, body: { items: [], total: 0, limit: 50, offset: 0 } },
  });
  const screen = await mount();
  await act(() => auth.signIn('eng@example.test', 'pw'));
  expect(screen.getByTestId('state')).toHaveTextContent('in:verified');
  expect(calls[0].body).toEqual({ email: 'eng@example.test', password: 'pw', issue_token: true });
  expect(store.get('itw.session.token')).toBe('session-token-1');
  await api('/alerts');
  expect(calls[1].headers.Authorization).toBe('Bearer session-token-1');
});

test('restores a stored session after checking it with the server', async () => {
  store.set('itw.session.token', 'tok');
  store.set('itw.session.expires', FUTURE());
  const { calls } = mockFetch({ '/auth/me': { status: 200, body: ME } });
  const screen = await mount();
  expect(screen.getByTestId('state')).toHaveTextContent('in:verified');
  expect(calls[0].headers.Authorization).toBe('Bearer tok');
});

test('offline start opens with the cached profile, marked unverified', async () => {
  store.set('itw.session.token', 'tok');
  store.set('itw.session.expires', FUTURE());
  store.set('itw.session.user', ME.user.id);
  await cacheWrite(ME.user.id, '/auth/me', ME);
  mockFetch({ '/auth/me': new TypeError('Network request failed') });
  const screen = await mount();
  expect(screen.getByTestId('state')).toHaveTextContent('in:offline');
});

test('an expired stored session is cleared', async () => {
  store.set('itw.session.token', 'tok');
  store.set('itw.session.expires', String(Date.now() - 1000));
  mockFetch({});
  const screen = await mount();
  expect(screen.getByTestId('state')).toHaveTextContent(/^out:Your session has ended/);
  expect(store.has('itw.session.token')).toBe(false);
});

test('a revoked session (401) signs out and wipes cached data', async () => {
  store.set('itw.session.token', 'tok');
  store.set('itw.session.expires', FUTURE());
  mockFetch({ '/auth/me': { status: 200, body: ME }, '/alerts': { status: 401, body: { detail: 'Session expired or revoked; sign in again' } } });
  const screen = await mount();
  await cacheWrite(ME.user.id, '/alerts', { items: [] });
  await act(async () => {
    await api('/alerts').catch(() => {});
  });
  await waitFor(() => expect(screen.getByTestId('state')).toHaveTextContent(/^out:Your session has ended/));
  expect(store.has('itw.session.token')).toBe(false);
  expect(await cacheRead(ME.user.id, '/alerts')).toBeNull();
});

test('sign-out tells the server and clears the device', async () => {
  store.set('itw.session.token', 'tok');
  store.set('itw.session.expires', FUTURE());
  const { calls } = mockFetch({ '/auth/me': { status: 200, body: ME }, 'POST /auth/logout': { status: 204 } });
  const screen = await mount();
  await act(() => auth.signOut());
  expect(calls.map((c) => `${c.method} ${c.path}`)).toContain('POST /auth/logout');
  expect(screen.getByTestId('state')).toHaveTextContent('out:');
  expect(store.size).toBe(0);
});

test('signs out when the session expiry passes while the app is open', async () => {
  store.set('itw.session.token', 'tok');
  store.set('itw.session.expires', String(Date.now() + 200));
  mockFetch({ '/auth/me': { status: 200, body: ME } });
  const screen = await mount();
  expect(screen.getByTestId('state')).toHaveTextContent('in:verified');
  await waitFor(() => expect(screen.getByTestId('state')).toHaveTextContent(/^out:Your session has ended/), { timeout: 2000 });
});
