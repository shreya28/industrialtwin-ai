/**
 * HTTP client for the IndustrialTwin AI API.
 *
 * - Authenticates with `Authorization: Bearer <session token>` (the token comes from
 *   POST /auth/login with issue_token=true and lives in secure storage, see lib/auth.tsx).
 * - Every request has a timeout, so a dead network shows an error instead of a spinner forever.
 * - A 401 on any non-auth route means the session expired or was revoked: the registered
 *   handler signs the user out and the app returns to the sign-in screen.
 *
 * EXPO_PUBLIC_* values are inlined into the app bundle: never put secrets in them.
 * On a physical device, set EXPO_PUBLIC_API_URL to an address the phone can reach.
 */
export const API_BASE_URL = (process.env.EXPO_PUBLIC_API_URL ?? 'http://localhost:8000').replace(/\/+$/, '');
export const API_PREFIX = '/api/v1';
const DEFAULT_TIMEOUT_MS = 15_000;

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = 'ApiError';
  }

  /** True when the request never got an HTTP answer (offline, DNS, timeout). */
  get network(): boolean {
    return this.status === 0;
  }
}

type ApiConfig = {
  getToken: () => string | null;
  onUnauthorized: () => void;
};

let config: ApiConfig = { getToken: () => null, onUnauthorized: () => {} };

export function configureApi(next: ApiConfig): void {
  config = next;
}

export type Query = Record<string, string | number | boolean | null | undefined | (string | number)[]>;

export function buildQuery(query?: Query): string {
  if (!query) return '';
  const parts: string[] = [];
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === '') continue;
    const values = Array.isArray(v) ? v : [v];
    for (const item of values) parts.push(`${encodeURIComponent(k)}=${encodeURIComponent(String(item))}`);
  }
  return parts.length ? `?${parts.join('&')}` : '';
}

/** The API's error body is {"detail": string} or, for validation errors, a list. */
export function errorMessage(status: number, body: unknown): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as { msg?: unknown };
    if (typeof first?.msg === 'string') return first.msg;
  }
  if (status === 404) return 'Not found, or you no longer have access to it';
  if (status === 403) return 'Your role does not allow this';
  if (status >= 500) return 'The server had a problem; try again shortly';
  return `Request failed (${status})`;
}

type RequestOptions = {
  method?: 'GET' | 'POST' | 'PATCH' | 'DELETE';
  query?: Query;
  body?: unknown;
  signal?: AbortSignal;
  timeoutMs?: number;
};

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', query, body, signal, timeoutMs = DEFAULT_TIMEOUT_MS } = options;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const onAbort = () => controller.abort();
  signal?.addEventListener('abort', onAbort);

  const headers: Record<string, string> = { Accept: 'application/json' };
  const token = config.getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';

  let res: Response;
  try {
    res = await fetch(`${API_BASE_URL}${API_PREFIX}${path}${buildQuery(query)}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
      // The session is the Bearer token; never rely on (or send) the web app's cookie.
      credentials: 'omit',
    });
  } catch (err) {
    if (signal?.aborted) throw err;
    throw new ApiError(0, controller.signal.aborted ? 'The server took too long to answer' : 'Cannot reach the server');
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', onAbort);
  }

  if (res.status === 204) return undefined as T;
  let payload: unknown = null;
  try {
    payload = await res.json();
  } catch {
    payload = null;
  }
  if (!res.ok) {
    if (res.status === 401 && token && !path.startsWith('/auth/login')) config.onUnauthorized();
    throw new ApiError(res.status, errorMessage(res.status, payload));
  }
  return payload as T;
}

/** Mirrors services/api/app/schemas/health.py */
export type HealthResponse = {
  status: 'ok' | 'degraded';
  service: string;
  version: string;
  environment: string;
  dependencies: { name: string; status: 'ok' | 'unavailable' | 'disabled'; latency_ms: number | null; detail: string | null }[];
};

export function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return api<HealthResponse>('/health', { signal });
}

export function describeError(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return 'Unknown error';
}
