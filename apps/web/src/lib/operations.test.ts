import { describe, expect, it } from "vitest";

import {
  eventText,
  formatDuration,
  fromLocalInput,
  INCIDENT_NEXT,
  query,
  toLocalInput,
  WORK_ORDER_NEXT,
} from "@/lib/operations";

describe("query", () => {
  it("skips empty values and repeats arrays", () => {
    expect(query({ a: "x", b: "", c: undefined, d: null, e: ["1", "2"], f: false, g: 0 })).toBe(
      "?a=x&e=1&e=2&f=false&g=0",
    );
    expect(query({})).toBe("");
  });
});

describe("formatDuration", () => {
  it.each([
    [null, "—"],
    [42, "42 s"],
    [125, "2 m"],
    [3 * 3600 + 12 * 60, "3 h 12 m"],
    [52 * 3600, "2 d 4 h"],
    [-5, "0 s"],
  ])("%s → %s", (s, out) => {
    expect(formatDuration(s)).toBe(out);
  });
});

describe("datetime-local round trip", () => {
  it("keeps the minute", () => {
    const iso = new Date(2026, 11, 2, 9, 30).toISOString();
    expect(fromLocalInput(toLocalInput(iso))).toBe(iso);
    expect(fromLocalInput("")).toBeNull();
    expect(fromLocalInput("not a date")).toBeNull();
  });
});

describe("lifecycles", () => {
  it("only closed incidents and finished work orders are terminal", () => {
    expect(INCIDENT_NEXT.closed).toEqual([]);
    expect(INCIDENT_NEXT.resolved).toContain("investigating"); // reopen
    expect(WORK_ORDER_NEXT.completed).toEqual([]);
    expect(WORK_ORDER_NEXT.cancelled).toEqual([]);
    expect(WORK_ORDER_NEXT.pending).not.toContain("completed"); // must start work first
  });
});

describe("eventText", () => {
  const base = { id: "1", at: "", actor: null, note: null, data: {} };
  it("describes status changes and assignments", () => {
    expect(
      eventText({ ...base, kind: "status_changed", from_status: "open", to_status: "investigating" }),
    ).toBe("Open → Investigating");
    expect(
      eventText({ ...base, kind: "assigned", from_status: null, to_status: null, data: { assignee: "Ravi" } }),
    ).toBe("Assigned to Ravi");
  });
});
