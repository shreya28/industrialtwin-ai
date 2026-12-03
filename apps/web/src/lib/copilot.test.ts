import { describe, expect, it } from "vitest";

import {
  contextFromParams,
  copilotHref,
  fmtTokens,
  fmtUsd,
  parseAnswer,
  parseInline,
  safeLink,
  suggestionsFor,
} from "@/lib/copilot";

const ID = "3f2b8c1e-5d6a-4b7c-8e9f-0a1b2c3d4e5f";

describe("page context", () => {
  it("keeps only known keys with valid ids", () => {
    const ctx = contextFromParams(
      new URLSearchParams({ machine_id: ID, site_id: "not-a-uuid", evil: ID, page: "machine" }),
    );
    expect(ctx).toEqual({ machine_id: ID, page: "machine" });
    expect(contextFromParams(new URLSearchParams({ page: "<script>" }))).toEqual({});
  });

  it("round-trips through a copilot link", () => {
    const href = copilotHref({ machine_id: ID, page: "machine" }, "Why is it hot?");
    expect(href.startsWith("/copilot?")).toBe(true);
    const params = new URLSearchParams(href.split("?")[1]);
    expect(params.get("q")).toBe("Why is it hot?");
    expect(contextFromParams(params)).toEqual({ machine_id: ID, page: "machine" });
    expect(copilotHref()).toBe("/copilot");
  });

  it("offers machine questions only with a machine", () => {
    expect(suggestionsFor({}).some((s) => s.needs)).toBe(false);
    expect(suggestionsFor({ machine_id: ID }).some((s) => s.needs === "machine_id")).toBe(true);
  });
});

describe("answer rendering", () => {
  it("parses bold and code without HTML", () => {
    expect(parseInline("**PMP-1** at `4.1` <b>x</b>")).toEqual([
      { text: "PMP-1", bold: true, code: false },
      { text: " at ", bold: false, code: false },
      { text: "4.1", bold: false, code: true },
      { text: " <b>x</b>", bold: false, code: false },
    ]);
  });

  it("splits paragraphs, lists and headings", () => {
    const blocks = parseAnswer(
      "## Ranking\n1. **PMP-1** 72%\n2. GBX-7 35%\n\nNote one\ncontinues\n- a\n- b",
    );
    expect(blocks.map((b) => b.kind)).toEqual(["heading", "list", "paragraph", "list"]);
    const ordered = blocks[1];
    expect(ordered.kind === "list" && ordered.ordered && ordered.items.length).toBe(2);
    const para = blocks[2];
    expect(para.kind === "paragraph" && para.spans[0].text).toBe("Note one continues");
  });

  it("follows only in-app links", () => {
    expect(safeLink("/machines/1")).toBe("/machines/1");
    expect(safeLink("//evil.example/x")).toBeNull();
    expect(safeLink("https://evil.example")).toBeNull();
    expect(safeLink("javascript:alert(1)")).toBeNull();
    expect(safeLink(null)).toBeNull();
  });
});

describe("usage formatting", () => {
  it("formats tokens and cost", () => {
    expect(fmtTokens(950)).toBe("950");
    expect(fmtTokens(12_300)).toBe("12.3k");
    expect(fmtTokens(2_500_000)).toBe("2.5M");
    expect(fmtUsd(null)).toBe("not priced");
    expect(fmtUsd(0)).toBe("$0");
    expect(fmtUsd(0.004)).toBe("<$0.01");
    expect(fmtUsd(1.234)).toBe("$1.23");
  });
});
