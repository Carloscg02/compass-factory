import { useState } from "react";
import type { MetaResponse, TaskRecord } from "@/api/types";
import { withRepoWorkflows } from "@/features/factory/workflowRoles";
import { getWorkflowStages, resolveRepoAlias } from "@/hooks/useMeta";
import type { NotificationSsePayload } from "@/realtime/events";
import { useRealtimeEvents } from "@/realtime/RealtimeProvider";
import { useTaskStream } from "@/realtime/useTaskStream";
import { ConsoleBlock, Disclosure } from "@/ui/Disclosure";
import { MetaSep, RowLink } from "@/ui/Layout";
import { ProgressLine } from "@/ui/ProgressLine";
import { SignalGlyph } from "@/ui/Status";
import { formatElapsed, useNowMs } from "./time";

type StageOverride = {
  stageId: string;
  completed: boolean;
  /** Snapshot of task.current_stage when this SSE event arrived. */
  baseStage: string;
};

/**
 * Live execution row: pulsing dot, stage counter n/N updated via SSE,
 * ticking tabular clock, 2px progress line, and lazy console disclosure.
 */
export function LiveRunRow({ task, meta }: { task: TaskRecord; meta?: MetaResponse }) {
  const [consoleOpen, setConsoleOpen] = useState(false);
  const nowMs = useNowMs(1000);
  const [sseOverride, setSseOverride] = useState<StageOverride | null>(null);

  useRealtimeEvents((event) => {
    if (event.type !== "stage_started" && event.type !== "stage_completed") return;
    const payload = event.data as Partial<NotificationSsePayload> | null;
    if (!payload || payload.task_id !== task.task_id || !payload.stage_id) return;
    setSseOverride({
      stageId: payload.stage_id,
      completed: event.type === "stage_completed",
      baseStage: task.current_stage,
    });
  });

  // Open the per-task SSE stream ONLY while the console disclosure is expanded.
  const { lines } = useTaskStream(task.task_id, consoleOpen);

  const repoLabel = resolveRepoAlias(task.repo_path, meta?.repos);
  const stages = getWorkflowStages(task.workflow_name, withRepoWorkflows(meta, repoLabel));
  const effectiveOverride =
    sseOverride && sseOverride.baseStage === task.current_stage ? sseOverride : null;

  let displayStage = effectiveOverride ? effectiveOverride.stageId : task.current_stage;
  let currentStep = 0;
  const totalSteps = stages.length;

  if (totalSteps > 0) {
    const rawIdx = stages.findIndex((s) => s.id === displayStage);
    if (rawIdx >= 0) {
      const idx = effectiveOverride?.completed ? Math.min(totalSteps - 1, rawIdx + 1) : rawIdx;
      currentStep = idx + 1;
      displayStage = stages[idx].id;
    }
  }

  const progressValue = totalSteps > 0 && currentStep > 0 ? currentStep / totalSteps : undefined;
  const progressLabel =
    totalSteps > 0 && currentStep > 0
      ? `Progreso de ${task.title}: etapa ${currentStep} de ${totalSteps}`
      : `Progreso de ${task.title}: etapa ${displayStage}`;

  return (
    <li className="min-w-0">
      <RowLink
        to={`/tasks/${encodeURIComponent(task.task_id)}/thread`}
        className="border-b-0"
        leading={<SignalGlyph tone="running" active />}
        title={task.title}
        meta={
          <>
            <span>{repoLabel}</span>
            <MetaSep />
            <span>{task.workflow_name}</span>
            <MetaSep />
            <span className="font-mono">{displayStage}</span>
            {totalSteps > 0 && currentStep > 0 && (
              <span className="num font-mono text-text-primary">
                {currentStep}/{totalSteps}
              </span>
            )}
          </>
        }
        trailing={<span className="num font-mono">{formatElapsed(task.created_at, nowMs)}</span>}
      />
      <ProgressLine value={progressValue} label={progressLabel} />
      <div className="border-b border-border-subtle px-4 py-1.5 lg:px-6">
        <Disclosure
          summary="Consola"
          hint={lines.length > 0 ? String(lines.length) : undefined}
          open={consoleOpen}
          onOpenChange={setConsoleOpen}
        >
          <div className="pb-2">
            <ConsoleBlock label={`Consola de ${task.title}`} lines={lines} />
          </div>
        </Disclosure>
      </div>
    </li>
  );
}
