import { describe, expect, it } from "vitest";
import { parseAuditReport } from "@/features/task/parseAuditReport";

const approvedReport = [
  "AUDIT_V1: " +
    JSON.stringify({
      blockers: [],
      verified: [
        {
          scenario: "budget-limit-default-10",
          location: "src/core/budget.py:42",
          observed: "DEFAULT_MAX_ORDER_CALLS = 10",
          evidence: "budget-limit-default-10 => default is 10",
        },
      ],
      suggestions: ["Separar el helper de serialización."],
    }),
  "VERDICT: APPROVED",
].join("\n");

const blockerReport = [
  "AUDIT_V1: " +
    JSON.stringify({
      blockers: [
        {
          cause: "missing-validation",
          severity: "CRITICAL",
          criterion: "CA-1",
          location: "src/parser.py:42",
          scenario: "parse([])",
          evidence: "observed exception instead of []",
        },
      ],
      verified: [],
      suggestions: [],
    }),
  "VERDICT: REQUEST_CHANGES",
].join("\n");

describe("parseAuditReport", () => {
  it("parses an approved report with verified scenarios and suggestions", () => {
    const report = parseAuditReport(approvedReport);
    expect(report).not.toBeNull();
    expect(report?.verdict).toBe("APPROVED");
    expect(report?.blockers).toEqual([]);
    expect(report?.verified).toHaveLength(1);
    expect(report?.verified[0].scenario).toBe("budget-limit-default-10");
    expect(report?.suggestions).toEqual(["Separar el helper de serialización."]);
  });

  it("parses blockers with severity, criterion, location, scenario and evidence", () => {
    const report = parseAuditReport(blockerReport);
    expect(report?.verdict).toBe("REQUEST_CHANGES");
    expect(report?.blockers).toHaveLength(1);
    expect(report?.blockers[0]).toMatchObject({
      severity: "CRITICAL",
      criterion: "CA-1",
      location: "src/parser.py:42",
      scenario: "parse([])",
      evidence: "observed exception instead of []",
    });
  });

  it.each([
    ["empty", ""],
    ["missing audit line", "VERDICT: APPROVED"],
    ["missing verdict", 'AUDIT_V1: {"blockers":[],"verified":[],"suggestions":[]}'],
    ["corrupt json", "AUDIT_V1: {broken\nVERDICT: APPROVED"],
    [
      "duplicate audit line",
      `${approvedReport}\nAUDIT_V1: {"blockers":[],"verified":[],"suggestions":[]}`,
    ],
    [
      "non-object root",
      'AUDIT_V1: []\nVERDICT: APPROVED',
    ],
    [
      "missing arrays",
      'AUDIT_V1: {"blockers":[]}\nVERDICT: APPROVED',
    ],
    [
      "wrong blocker type",
      'AUDIT_V1: {"blockers":["x"],"verified":[],"suggestions":[]}\nVERDICT: REQUEST_CHANGES',
    ],
    [
      "blocker missing evidence",
      'AUDIT_V1: {"blockers":[{"severity":"MAJOR","criterion":"CA-1","location":"a.py:1","scenario":"s"}],"verified":[],"suggestions":[]}\nVERDICT: REQUEST_CHANGES',
    ],
    [
      "verified wrong shape",
      'AUDIT_V1: {"blockers":[],"verified":[{"scenario":"s"}],"suggestions":[]}\nVERDICT: APPROVED',
    ],
    [
      "non-string suggestion",
      'AUDIT_V1: {"blockers":[],"verified":[],"suggestions":[1]}\nVERDICT: APPROVED',
    ],
    [
      "unknown verdict",
      'AUDIT_V1: {"blockers":[],"verified":[],"suggestions":[]}\nVERDICT: MAYBE',
    ],
  ])("returns null for %s", (_name, raw) => {
    expect(parseAuditReport(raw)).toBeNull();
  });

  it("returns null when the VERDICT line is duplicated", () => {
    const raw = [approvedReport, "VERDICT: REQUEST_CHANGES"].join("\n");
    expect(parseAuditReport(raw)).toBeNull();
  });

  it("does not pollute Object.prototype when the report JSON contains __proto__", () => {
    const raw = [
      'AUDIT_V1: {"__proto__":{"polluted":true},"blockers":[],"verified":[],"suggestions":[]}',
      "VERDICT: APPROVED",
    ].join("\n");
    const report = parseAuditReport(raw);
    expect(report).not.toBeNull();
    expect(report?.verdict).toBe("APPROVED");
    expect((Object.prototype as Record<string, unknown>).polluted).toBeUndefined();
    expect(Object.prototype.hasOwnProperty.call(report, "__proto__")).toBe(false);
  });

  it("accepts fenced case-insensitive headers and harmless extra metadata fields", () => {
    const raw = [
      "```json",
      "audit_v1: " +
        JSON.stringify({
          blockers: [
            {
              cause: "missing-guard",
              severity: "MAJOR",
              criterion: "CA-2",
              location: "src/app.py:10",
              scenario: "empty input",
              evidence: "raised ValueError",
              extra: { nested: true },
            },
          ],
          verified: [],
          suggestions: ["Simplificar validación."],
        }),
      "verdict: request_changes",
      "```",
    ].join("\n");
    const report = parseAuditReport(raw);
    expect(report).not.toBeNull();
    expect(report?.verdict).toBe("REQUEST_CHANGES");
    expect(report?.blockers[0]).toMatchObject({
      cause: "missing-guard",
      severity: "MAJOR",
      criterion: "CA-2",
    });
  });
});
