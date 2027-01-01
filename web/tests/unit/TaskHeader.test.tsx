import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { MetaResponse, StepRunRecord, TaskRecord } from "@/api/types";
import { formatDurationSec } from "@/features/attention/time";
import { TaskHeader } from "@/features/task/TaskHeader";
import metaFixture from "../fixtures/api/meta.json";
import taskCompletedFixture from "../fixtures/api/task-completed.json";

const baseTask = taskCompletedFixture.task as unknown as TaskRecord;
const baseStepRuns = taskCompletedFixture.step_runs as unknown as StepRunRecord[];
const meta = metaFixture as unknown as MetaResponse;

function makeStepRun(id: number, durationSec: number): StepRunRecord {
  return {
    ...baseStepRuns[0],
    id,
    duration_sec: durationSec,
  };
}

describe("formatDurationSec", () => {
  it("formats non-positive, sub-minute, minute, and hour durations without carry bugs", () => {
    expect(formatDurationSec(0)).toBe("0s");
    expect(formatDurationSec(-5)).toBe("0s");
    expect(formatDurationSec(Number.NaN)).toBe("0s");
    expect(formatDurationSec(12.34)).toBe("12.3s");
    expect(formatDurationSec(119.8)).toBe("2m 00s");
    expect(formatDurationSec(83)).toBe("1m 23s");
    expect(formatDurationSec(3665)).toBe("1h 01m");
  });
});

describe("TaskHeader", () => {
  it("shows summed stage duration alongside cost, tokens, and step count", () => {
    const stepRuns: StepRunRecord[] = [
      makeStepRun(1, 12.4),
      makeStepRun(2, 70.6),
    ];

    render(<TaskHeader task={baseTask} stepRuns={stepRuns} meta={meta} />);

    expect(screen.getByText("$0.045")).toBeInTheDocument();
    expect(screen.getByText("1.8k tok")).toBeInTheDocument();
    expect(screen.getByText("1m 23s")).toBeInTheDocument();
    expect(screen.getByText("2 pasos")).toBeInTheDocument();
  });

  it("renders 0s when stepRuns is empty or has invalid durations and preserves metadata", () => {
    const stepRuns: StepRunRecord[] = [
      makeStepRun(1, Number.NaN),
      makeStepRun(2, -4),
    ];

    const { rerender } = render(<TaskHeader task={baseTask} stepRuns={[]} meta={meta} />);
    expect(screen.getByText("0s")).toBeInTheDocument();
    expect(screen.getByText("0 pasos")).toBeInTheDocument();
    expect(screen.getByText(baseTask.workflow_name)).toBeInTheDocument();
    expect(screen.getByText(baseTask.current_stage)).toBeInTheDocument();

    rerender(<TaskHeader task={baseTask} stepRuns={stepRuns} meta={meta} />);
    expect(screen.getByText("0s")).toBeInTheDocument();
    expect(screen.getByText("2 pasos")).toBeInTheDocument();
  });

  it("renders a safe external PR link when pr_url exists and rejects unsafe URLs", () => {
    const { rerender } = render(
      <TaskHeader
        task={{ ...baseTask, pr_url: "https://github.com/org/repo/pull/12" }}
        stepRuns={[]}
        meta={meta}
      />,
    );
    const link = screen.getByRole("link", { name: "PR #12" });
    expect(link).toHaveAttribute("href", "https://github.com/org/repo/pull/12");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");

    rerender(
      <TaskHeader
        task={{ ...baseTask, pr_url: "javascript:alert(1)" }}
        stepRuns={[]}
        meta={meta}
      />,
    );
    expect(screen.queryByRole("link", { name: /PR #|Ver PR/ })).toBeNull();
  });
});
