/**
 * Public runtime configuration. Only NEXT_PUBLIC_* values are available in the browser,
 * and they are inlined at build time — never put secrets here.
 */
export const config = {
  apiBaseUrl: process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
} as const;
