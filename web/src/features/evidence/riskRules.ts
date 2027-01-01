import type { ExplainedRiskRule } from "@/api/types";

export interface GroupedRiskRules {
  regular: ExplainedRiskRule[];
  tampering: ExplainedRiskRule[];
}

/** Split `test_tampering:*` rules so consumers can collapse repeated alerts. */
export function groupRiskRules(rules: readonly ExplainedRiskRule[]): GroupedRiskRules {
  const regular: ExplainedRiskRule[] = [];
  const tampering: ExplainedRiskRule[] = [];
  for (const rule of rules) {
    if (rule.code.startsWith("test_tampering:")) tampering.push(rule);
    else regular.push(rule);
  }
  return { regular, tampering };
}
