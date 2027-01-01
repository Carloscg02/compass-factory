import { describe, expect, it } from "vitest";
import { parsePrLink } from "@/features/task/prLink";

describe("parsePrLink", () => {
  it("formats pull request URLs as PR #N", () => {
    expect(parsePrLink("https://github.com/org/repo/pull/12")).toEqual({
      href: "https://github.com/org/repo/pull/12",
      label: "PR #12",
    });
    expect(parsePrLink("https://github.com/org/repo/pull/12/files")?.label).toBe("PR #12");
    expect(parsePrLink("http://example.test/pull/7/?tab=1")?.label).toBe("PR #7");
  });

  it("uses Ver PR for other valid external URLs", () => {
    expect(
      parsePrLink("https://gitlab.example/org/repo/-/merge_requests/3"),
    ).toEqual({
      href: "https://gitlab.example/org/repo/-/merge_requests/3",
      label: "Ver PR",
    });
  });

  it.each([
    "javascript:alert(1)",
    "JAVASCRIPT:alert(1)",
    "data:text/html,<h1>x</h1>",
    "vbscript:msgbox(1)",
    "/pull/12",
    "not a url",
    "",
    "   ",
    null,
    undefined,
  ])("rejects unsafe or malformed URL %s", (raw) => {
    expect(parsePrLink(raw)).toBeNull();
  });
});
