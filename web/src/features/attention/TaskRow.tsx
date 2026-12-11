import type { TaskRecord } from "@/api/types";
import { labelForStatus, toneForStatus } from "@/domain/status";
import { MetaSep, RowLink } from "@/ui/Layout";
import { SignalGlyph } from "@/ui/Status";
import { formatCostUsd, formatRelativeTime, useNowMs } from "./time";

export function TaskRow({ task, repoLabel }: { task: TaskRecord; repoLabel: string }) {
  const now = useNowMs(60_000);
  return (
    <li className="min-w-0">
      <RowLink
        to={`/tasks/${encodeURIComponent(task.task_id)}/thread`}
        leading={<SignalGlyph tone={toneForStatus(task.status)} active={task.status === "RUNNING"} />}
        title={task.title}
        meta={
          <>
            <span>{repoLabel}</span>
            <MetaSep />
            <span className="font-mono">{labelForStatus(task.status)}</span>
            <MetaSep />
            <span>{task.workflow_name}</span>
            {task.total_cost_usd > 0 && (
              <>
                <MetaSep />
                <span className="num font-mono">{formatCostUsd(task.total_cost_usd)}</span>
              </>
            )}
          </>
        }
        trailing={<span className="num">{formatRelativeTime(task.updated_at, now)}</span>}
      />
    </li>
  );
}
