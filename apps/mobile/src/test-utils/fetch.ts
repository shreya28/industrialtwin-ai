/** A fetch stub for tests: route handlers by method + path, record every call. No network. */
export type Call = { method: string; url: string; path: string; headers: Record<string, string>; body: unknown };
type Reply = { status: number; body?: unknown } | Error;
type Handler = (call: Call) => Reply | Promise<Reply>;

export function mockFetch(routes: Record<string, Handler | Reply>) {
  const calls: Call[] = [];
  const fn = jest.fn(async (url: string, init: RequestInit = {}) => {
    const u = new URL(url);
    const path = u.pathname.replace(/^\/api\/v1/, '');
    const call: Call = {
      method: init.method ?? 'GET',
      url,
      path,
      headers: (init.headers ?? {}) as Record<string, string>,
      body: init.body ? JSON.parse(String(init.body)) : undefined,
    };
    calls.push(call);
    const route = routes[`${call.method} ${path}`] ?? routes[path];
    if (!route) return fakeResponse({ status: 404, body: { detail: 'Not Found' } });
    const reply = typeof route === 'function' ? await route(call) : route;
    if (reply instanceof Error) throw reply;
    return fakeResponse(reply);
  });
  (globalThis as { fetch: unknown }).fetch = fn;
  return { calls, fn };
}

function fakeResponse({ status, body }: { status: number; body?: unknown }) {
  return {
    status,
    ok: status >= 200 && status < 300,
    json: async () => {
      if (body === undefined) throw new Error('no body');
      return body;
    },
  };
}

export const ME = {
  user: { id: '11111111-1111-4111-8111-111111111111', name: 'Test Engineer', email: 'eng@example.test', role: 'maintenance_engineer', role_label: 'Maintenance engineer' },
  organization: { id: '22222222-2222-4222-8222-222222222222', slug: 'acme', name: 'Acme Test' },
  permissions: ['alerts.respond', 'incidents.create', 'incidents.manage', 'notes.add', 'work_orders.manage'],
  all_sites: false,
  sites: [
    { id: '33333333-3333-4333-8333-333333333333', code: 'PLT-A', name: 'Plant A', archived: false },
    { id: '44444444-4444-4444-8444-444444444444', code: 'PLT-B', name: 'Plant B', archived: true },
  ],
  is_platform_org: false,
};
