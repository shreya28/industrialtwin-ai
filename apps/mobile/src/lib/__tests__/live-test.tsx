import { act, render } from '@testing-library/react-native';
import { Text } from 'react-native';

import { configureApi } from '@/lib/api';
import { backoffMs, LiveProvider, liveUrl, useLive, useLiveEvent } from '@/lib/live';
import { mockFetch } from '@/test-utils/fetch';

class FakeSocket {
  static all: FakeSocket[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  constructor(
    public url: string,
    public token: string,
  ) {
    FakeSocket.all.push(this);
  }
  close() {
    this.closed = true;
    this.onclose?.({ code: 1000 });
  }
}
const factory = (url: string, token: string) => new FakeSocket(url, token) as unknown as WebSocket;

function Probe({ onReadings }: { onReadings: (n: number) => void }) {
  const { status } = useLive();
  useLiveEvent('readings', (m) => onReadings((m.items as unknown[]).length));
  return <Text testID="status">{status}</Text>;
}

beforeEach(() => {
  FakeSocket.all = [];
  jest.useFakeTimers();
});
afterEach(() => jest.useRealTimers());

test('url and backoff', () => {
  expect(liveUrl('https://api.example.test')).toBe('wss://api.example.test/api/v1/ws/live');
  expect(backoffMs(0, () => 0.5)).toBe(1000);
  expect(backoffMs(3, () => 0.5)).toBe(8000);
  expect(backoffMs(10, () => 0.5)).toBe(30000);
  expect(backoffMs(0, () => 0)).toBe(800);
  expect(backoffMs(0, () => 1)).toBe(1200);
});

test('connects with the token, dispatches messages, reconnects with backoff', async () => {
  const onReadings = jest.fn();
  const screen = await render(
    <LiveProvider token="tok" factory={factory}>
      <Probe onReadings={onReadings} />
    </LiveProvider>,
  );
  expect(FakeSocket.all).toHaveLength(1);
  expect(FakeSocket.all[0].token).toBe('tok');
  expect(screen.getByTestId('status')).toHaveTextContent('connecting');

  await act(async () => {
    FakeSocket.all[0].onopen?.();
  });
  expect(screen.getByTestId('status')).toHaveTextContent('live');
  await act(async () => {
    FakeSocket.all[0].onmessage?.({ data: JSON.stringify({ type: 'readings', items: [1, 2] }) });
  });
  await act(async () => {
    FakeSocket.all[0].onmessage?.({ data: 'not json' });
  });
  expect(onReadings).toHaveBeenCalledWith(2);

  // Network drop: reconnecting, then a new socket after the backoff.
  await act(async () => {
    FakeSocket.all[0].onclose?.({ code: 1006 });
  });
  expect(screen.getByTestId('status')).toHaveTextContent('reconnecting');
  await act(async () => {
    jest.advanceTimersByTime(1300);
  });
  expect(FakeSocket.all).toHaveLength(2);
  await screen.unmount();
  expect(FakeSocket.all[1].closed).toBe(true);
});

test('silence closes the socket so it reconnects', async () => {
  await render(
    <LiveProvider token="tok" factory={factory}>
      <Probe onReadings={() => {}} />
    </LiveProvider>,
  );
  await act(async () => {
    FakeSocket.all[0].onopen?.();
  });
  await act(async () => {
    jest.advanceTimersByTime(46_000);
  });
  expect(FakeSocket.all[0].closed).toBe(true);
});

test('a policy close (1008) re-checks the session', async () => {
  const { calls } = mockFetch({ '/auth/me': { status: 401, body: { detail: 'Session expired' } } });
  const onUnauthorized = jest.fn();
  configureApi({ getToken: () => 'tok', onUnauthorized });
  await render(
    <LiveProvider token="tok" factory={factory}>
      <Probe onReadings={() => {}} />
    </LiveProvider>,
  );
  await act(async () => {
    FakeSocket.all[0].onclose?.({ code: 1008 });
  });
  expect(calls.map((c) => c.path)).toEqual(['/auth/me']);
});

test('no token, no socket', async () => {
  await render(
    <LiveProvider token={null} factory={factory}>
      <Probe onReadings={() => {}} />
    </LiveProvider>,
  );
  expect(FakeSocket.all).toHaveLength(0);
});
