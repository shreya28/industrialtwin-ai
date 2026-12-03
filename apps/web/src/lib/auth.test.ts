import { describe, expect, it } from "vitest";

import { scopedPath } from "@/lib/api";
import { can, grantableRoles, safeNext, writable, type Me, type Permission, type Role } from "@/lib/auth";

const SITE_A = "11111111-1111-1111-1111-111111111111";
const SITE_B = "22222222-2222-2222-2222-222222222222";

const me = (role: Role, permissions: Permission[], over: Partial<Me> = {}): Me => ({
  user: { id: "u1", name: "Test", email: "t@example.test", role, role_label: role },
  organization: { id: "o1", slug: "acme", name: "Acme" },
  permissions,
  all_sites: false,
  sites: [
    { id: SITE_A, code: "A", name: "Site A", archived: false },
    { id: "33333333-3333-3333-3333-333333333333", code: "C", name: "Site C", archived: true },
  ],
  is_platform_org: false,
  ...over,
});

describe("can", () => {
  it("denies without a session or the permission", () => {
    expect(can(null, "site.view")).toBe(false);
    expect(can(me("viewer", ["site.view"]), "alerts.respond")).toBe(false);
  });

  it("checks site membership for site permissions", () => {
    const op = me("operator", ["site.view", "alerts.respond"]);
    expect(can(op, "alerts.respond")).toBe(true);
    expect(can(op, "alerts.respond", SITE_A)).toBe(true);
    expect(can(op, "alerts.respond", SITE_B)).toBe(false);
  });

  it("limits platform control to the platform organization", () => {
    const admin = me("org_admin", ["platform.control", "org.manage"]);
    expect(can(admin, "platform.control")).toBe(false);
    expect(can({ ...admin, is_platform_org: true }, "platform.control")).toBe(true);
    expect(can(admin, "org.manage", SITE_B)).toBe(true);
  });
});

describe("writable", () => {
  it("treats archived sites as read-only", () => {
    const m = me("operator", ["site.view"]);
    expect(writable(m, SITE_A)).toBe(true);
    expect(writable(m, "33333333-3333-3333-3333-333333333333")).toBe(false);
    expect(writable(m, null)).toBe(true);
  });
});

describe("grantableRoles", () => {
  it("lets admins grant every role and managers only lower ones", () => {
    expect(grantableRoles(me("org_admin", ["users.manage_all"]))).toHaveLength(5);
    expect(grantableRoles(me("site_manager", ["users.invite"]))).toEqual([
      "maintenance_engineer",
      "operator",
      "viewer",
    ]);
    expect(grantableRoles(me("operator", ["site.view"]))).toEqual([]);
    expect(grantableRoles(null)).toEqual([]);
  });
});

describe("safeNext", () => {
  it("follows only in-app paths", () => {
    expect(safeNext("/fleet?x=1")).toBe("/fleet?x=1");
    expect(safeNext(null)).toBe("/");
    expect(safeNext("https://evil.example")).toBe("/");
    expect(safeNext("//evil.example")).toBe("/");
    expect(safeNext("/\\evil.example")).toBe("/");
  });
});

describe("scopedPath", () => {
  it("adds site_id to scoped list requests only", () => {
    expect(scopedPath("/api/v1/alerts?status=open", SITE_A)).toBe(
      `/api/v1/alerts?status=open&site_id=${SITE_A}`,
    );
    expect(scopedPath("/api/v1/machines", SITE_A)).toBe(`/api/v1/machines?site_id=${SITE_A}`);
    expect(scopedPath("/api/v1/alerts/123", SITE_A)).toBe("/api/v1/alerts/123");
    expect(scopedPath("/api/v1/sites", SITE_A)).toBe("/api/v1/sites");
    expect(scopedPath("/api/v1/alerts", null)).toBe("/api/v1/alerts");
  });

  it("keeps an explicit site_id", () => {
    expect(scopedPath(`/api/v1/incidents?site_id=${SITE_B}`, SITE_A)).toBe(
      `/api/v1/incidents?site_id=${SITE_B}`,
    );
  });
});
