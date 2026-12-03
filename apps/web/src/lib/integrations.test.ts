import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ago,
  CONFIG_TEMPLATES,
  exportUrl,
  ImportRefused,
  integrationsApi,
  orderedCounters,
  parseConfig,
  statusTone,
  validSecretEnv,
} from "@/lib/integrations";

afterEach(() => vi.unstubAllGlobals());

describe("config editor", () => {
  it("accepts a JSON object and rejects anything else", () => {
    expect(parseConfig('{"interval_s": 5}')).toEqual({ ok: true, value: { interval_s: 5 } });
    expect(parseConfig("[1]").ok).toBe(false);
    expect(parseConfig("null").ok).toBe(false);
    const bad = parseConfig("{oops");
    expect(bad.ok).toBe(false);
    if (!bad.ok) expect(bad.error).toMatch(/not valid JSON/);
  });

  it("has a template for every kind that round-trips through the parser", () => {
    for (const template of Object.values(CONFIG_TEMPLATES)) {
      expect(parseConfig(JSON.stringify(template)).ok).toBe(true);
    }
  });

  it("never puts a credential in a template", () => {
    const text = JSON.stringify(CONFIG_TEMPLATES).toLowerCase();
    expect(text).not.toMatch(/password|api_key|secret|token/);
  });
});

describe("secret variable names", () => {
  it("follows the API's ITW_SECRET_ rule", () => {
    expect(validSecretEnv("ITW_SECRET_PLANT_BROKER")).toBe(true);
    expect(validSecretEnv("DATABASE_URL")).toBe(false);
    expect(validSecretEnv("ITW_SECRET_lower")).toBe(false);
    expect(validSecretEnv("ITW_SECRET_")).toBe(false);
  });
});

describe("display helpers", () => {
  it("maps status to a tone", () => {
    expect(statusTone("connected")).toBe("ok");
    expect(statusTone("degraded")).toBe("warn");
    expect(statusTone("error")).toBe("bad");
    expect(statusTone("disabled")).toBe("idle");
  });

  it("formats relative times", () => {
    const now = Date.parse("2026-01-01T12:00:00Z");
    expect(ago(null, now)).toBe("never");
    expect(ago("2026-01-01T11:59:58Z", now)).toBe("just now");
    expect(ago("2026-01-01T11:59:30Z", now)).toBe("30s ago");
    expect(ago("2026-01-01T11:50:00Z", now)).toBe("10 min ago");
    expect(ago("2026-01-01T09:00:00Z", now)).toBe("3 h ago");
    expect(ago("2025-12-30T12:00:00Z", now)).toBe("2 d ago");
  });

  it("orders ingest counters first", () => {
    const keys = orderedCounters({ zeta: 1, stored: 2, received: 3, duplicates: 0 }).map(
      ([k]) => k,
    );
    expect(keys).toEqual(["received", "stored", "duplicates", "zeta"]);
  });
});

describe("client", () => {
  it("scopes exports to a site only when one is chosen", () => {
    expect(exportUrl("alerts", null)).toMatch(/\/api\/v1\/integrations\/export\/alerts$/);
    expect(exportUrl("alerts", "abc")).toMatch(/export\/alerts\?site_id=abc$/);
  });

  it("surfaces the row-level plan when an import is refused", async () => {
    const plan = {
      kind: "machines",
      counts: { create: 0, unchanged: 0, conflict: 0, error: 1 },
      rows: [{ line: 2, key: "S1/PMP-1", action: "error", errors: ["bad"], differences: [] }],
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(JSON.stringify({ detail: { message: "Fix the rows", ...plan } }), {
          status: 422,
          headers: { "content-type": "application/json" },
        }),
      ),
    );
    const err = await integrationsApi.csv.commit("machines", "x").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ImportRefused);
    expect((err as ImportRefused).plan.rows[0].errors).toEqual(["bad"]);
    expect((err as ImportRefused).message).toBe("Fix the rows");
  });

  it("reports a plain error when the file itself is unreadable", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ detail: "Missing columns: tag" }), { status: 422 })),
    );
    const err = await integrationsApi.csv.commit("machines", "x").catch((e: unknown) => e);
    expect(err).not.toBeInstanceOf(ImportRefused);
    expect((err as Error).message).toBe("Missing columns: tag");
  });
});
