import { describe, expect, it } from "vitest";
import type { ExplainedRiskRule } from "@/api/types";
import { groupRiskRules } from "@/features/evidence/riskRules";

const rule = (code: string): ExplainedRiskRule => ({
  code,
  label: "Regla",
  explanation: `Explicación de ${code}`,
});

describe("groupRiskRules", () => {
  it("separates test_tampering rules from regular rules preserving order", () => {
    const grouped = groupRiskRules([
      rule("max_diff_lines:500>400"),
      rule("test_tampering:a"),
      rule("governance:protected_repo:org/repo"),
      rule("test_tampering:b"),
    ]);
    expect(grouped.regular.map((item) => item.code)).toEqual([
      "max_diff_lines:500>400",
      "governance:protected_repo:org/repo",
    ]);
    expect(grouped.tampering.map((item) => item.code)).toEqual([
      "test_tampering:a",
      "test_tampering:b",
    ]);
  });

  it("returns empty tampering when no tampering rules exist", () => {
    const grouped = groupRiskRules([rule("max_diff_lines:1>400")]);
    expect(grouped.regular).toHaveLength(1);
    expect(grouped.tampering).toEqual([]);
  });
});
