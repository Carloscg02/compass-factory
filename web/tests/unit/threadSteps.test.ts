import { describe, expect, it } from "vitest";
import type { StepRunRecord } from "@/api/types";
import {
  INTERNAL_STEP_RUNNERS,
  partitionThreadSteps,
  shouldCollapseContextBrief,
} from "@/features/task/threadSteps";

function step(id: number, overrides: Partial<StepRunRecord> = {}): StepRunRecord {
  return {
    id,
    task_id: "task-steps-1",
    stage_id: "build",
    role: "builder",
    runner: "opencode",
    model: "m1",
    attempt: 1,
    exit_code: 0,
    status: "success",
    duration_sec: 1,
    input_tokens: 0,
    output_tokens: 0,
    cached_tokens: 0,
    cost_usd: 0,
    summary: `step ${id}`,
    error: null,
    created_at: "2027-01-01T10:00:00Z",
    ...overrides,
  };
}

describe("shouldCollapseContextBrief", () => {
  it("keeps short briefs expanded", () => {
    expect(shouldCollapseContextBrief("")).toBe(false);
    expect(shouldCollapseContextBrief("a".repeat(400))).toBe(false);
    expect(shouldCollapseContextBrief("linea\n".repeat(6))).toBe(false);
  });

  it("collapses briefs over 400 characters or over 6 lines", () => {
    expect(shouldCollapseContextBrief("a".repeat(401))).toBe(true);
    expect(shouldCollapseContextBrief("linea\n".repeat(7))).toBe(true);
  });
});

describe("partitionThreadSteps", () => {
  it("separates internal telemetry runners from the main history", () => {
    expect(INTERNAL_STEP_RUNNERS).toContain("risk_gate");
    expect(INTERNAL_STEP_RUNNERS).toContain("early_feedback");
    expect(INTERNAL_STEP_RUNNERS).toContain("merge_governance");
    expect(INTERNAL_STEP_RUNNERS).not.toContain("docker_checker");

    const result = partitionThreadSteps([
      step(1, { stage_id: "build", runner: "opencode" }),
      step(2, { stage_id: "risk_gate", runner: "risk_gate" }),
      step(3, { stage_id: "early_feedback", runner: "early_feedback" }),
      step(4, { stage_id: "pr_delivery", runner: "pr_delivery" }),
    ]);
    expect(result.main.map((item) => item.id)).toEqual([1]);
    expect(result.internal.map((item) => item.id)).toEqual([2, 3, 4]);
    expect(result.supersededRetries).toEqual([]);
  });

  it("collapses superseded failures when there are no unrecovered failed stages", () => {
    const result = partitionThreadSteps([
      step(1, { stage_id: "build", status: "failure", exit_code: 1 }),
      step(2, { stage_id: "build", status: "success", exit_code: 0 }),
    ]);
    expect(result.main.map((item) => item.id)).toEqual([2]);
    expect(result.supersededRetries.map((item) => item.id)).toEqual([1]);
  });

  it("keeps one superseded retry visible when another failed stage is unrecovered", () => {
    const result = partitionThreadSteps([
      step(1, { stage_id: "check", status: "failure", exit_code: 1 }),
      step(2, { stage_id: "build", status: "success", exit_code: 0 }),
      step(3, { stage_id: "verify", status: "failure", exit_code: 1 }),
      step(4, { stage_id: "check", status: "success", exit_code: 0 }),
    ]);
    expect(result.main.map((item) => item.id)).toEqual([1, 2, 3, 4]);
    expect(result.supersededRetries).toEqual([]);
  });

  it("collapses two or more superseded retries even with unrecovered failures", () => {
    const result = partitionThreadSteps([
      step(1, { stage_id: "check", status: "failed", exit_code: 1 }),
      step(2, { stage_id: "check", status: "success", exit_code: 0 }),
      step(3, { stage_id: "check", status: "error", exit_code: 1 }),
      step(4, { stage_id: "check", status: "completed", exit_code: 0 }),
      step(5, { stage_id: "verify", status: "failure", exit_code: 1 }),
    ]);
    expect(result.supersededRetries.map((item) => item.id)).toEqual([1, 3]);
    expect(result.main.map((item) => item.id)).toEqual([2, 4, 5]);
  });
});
