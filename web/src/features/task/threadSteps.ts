import type { StepRunRecord } from "@/api/types";

export const INTERNAL_STEP_RUNNERS: ReadonlySet<string> = new Set([
  "early_feedback",
  "criteria_contract",
  "risk_gate",
  "merge_governance",
  "pr_delivery",
  "retry",
  "human_governance",
  "operational_context",
  "dependency_gate",
  "worker_recovery",
  "budget_breaker",
  "review_breaker",
  "order_contract",
  "final_audit",
  "brain_gate",
  "semantic_decision_gate",
  "rdd_gate",
  "git_sync",
]);

export interface PartitionedThreadSteps {
  main: StepRunRecord[];
  supersededRetries: StepRunRecord[];
  internal: StepRunRecord[];
}

/** Long briefs take over the thread; short ones stay inline. */
export function shouldCollapseContextBrief(brief: string): boolean {
  if (!brief) return false;
  if (brief.length > 400) return true;
  const lines = brief.split(/\r?\n/);
  if (lines.length > 0 && lines[lines.length - 1] === "") lines.pop();
  return lines.length > 6;
}

function normalize(value: string | null | undefined): string {
  return (value ?? "").trim().toLowerCase();
}

function isSuccessfulStep(step: StepRunRecord): boolean {
  const status = normalize(step.status);
  return (status === "success" || status === "completed") && step.exit_code === 0;
}

function isFailedStep(step: StepRunRecord): boolean {
  const status = normalize(step.status);
  if (status === "failed" || status === "failure" || status === "error") return true;
  return !isSuccessfulStep(step) && step.exit_code !== 0;
}

/**
 * Separate mechanical telemetry from the human-readable history and collapse
 * superseded retries conservatively so small diagnostic views stay intact.
 */
export function partitionThreadSteps(steps: readonly StepRunRecord[]): PartitionedThreadSteps {
  const internal: StepRunRecord[] = [];
  const external: StepRunRecord[] = [];
  for (const step of steps) {
    if (INTERNAL_STEP_RUNNERS.has(normalize(step.runner))) internal.push(step);
    else external.push(step);
  }

  const supersededIndexes = new Set<number>();
  external.forEach((step, index) => {
    if (!isFailedStep(step)) return;
    for (let later = index + 1; later < external.length; later += 1) {
      const candidate = external[later];
      if (candidate.stage_id === step.stage_id && isSuccessfulStep(candidate)) {
        supersededIndexes.add(index);
        break;
      }
    }
  });

  const hasUnrecoveredFailedStage = external.some(
    (step, index) => isFailedStep(step) && !supersededIndexes.has(index),
  );
  const shouldCollapse =
    !hasUnrecoveredFailedStage || supersededIndexes.size >= 2;

  const main: StepRunRecord[] = [];
  const supersededRetries: StepRunRecord[] = [];
  external.forEach((step, index) => {
    if (shouldCollapse && supersededIndexes.has(index)) supersededRetries.push(step);
    else main.push(step);
  });

  return { main, supersededRetries, internal };
}
