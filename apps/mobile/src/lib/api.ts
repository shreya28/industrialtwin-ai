/**
 * API client. EXPO_PUBLIC_* values are inlined into the app bundle — never put secrets here.
 * On a physical device, set EXPO_PUBLIC_API_URL to your machine's LAN IP (not localhost).
 */
export const API_BASE_URL = process.env.EXPO_PUBLIC_API_URL ?? 'http://localhost:8000';

/** Mirrors services/api/app/schemas/health.py */
export type DependencyStatus = {
  name: string;
  status: 'ok' | 'unavailable' | 'disabled';
  latency_ms: number | null;
  detail: string | null;
};

export type HealthResponse = {
  status: 'ok' | 'degraded';
  service: string;
  version: string;
  environment: string;
  dependencies: DependencyStatus[];
};

export async function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE_URL}/api/v1/health`, { signal });
  } catch (err) {
    if (signal?.aborted) throw err;
    throw new Error('API unreachable');
  }
  if (!res.ok) throw new Error(`Request failed (${res.status})`);
  return (await res.json()) as HealthResponse;
}
