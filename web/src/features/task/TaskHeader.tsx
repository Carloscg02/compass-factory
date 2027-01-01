import type { MetaResponse, StepRunRecord, TaskRecord } from "@/api/types";
import {
  formatCostUsd,
  formatDurationSec,
  formatRelativeTime,
  formatTokensCompact,
  useNowMs,
} from "@/features/attention/time";
import { resolveRepoAlias } from "@/hooks/useMeta";
import { MetaSep } from "@/ui/Layout";
import { StatusLabel } from "@/ui/Status";
import { parsePrLink } from "./prLink";

/**
 * Compact metadata header below ViewHeader showing status, repo, workflow,
 * preset, and tabular metrics (cost, tokens, duration, steps, updated timestamp).
 */
export function TaskHeader({
  task,
  stepRuns,
  meta,
}: {
  task: TaskRecord;
  stepRuns: readonly StepRunRecord[];
  meta?: MetaResponse;
}) {
  const now = useNowMs(60_000);
  const repoLabel = resolveRepoAlias(task.repo_path, meta?.repos);
  const prLink = parsePrLink(task.pr_url);
  const totalTokens = task.total_input_tokens + task.total_output_tokens;
  const totalDurationSec = stepRuns.reduce(
    (sum, step) => sum + (Number.isFinite(step.duration_sec) && step.duration_sec > 0 ? step.duration_sec : 0),
    0,
  );

  return (
    <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-border-subtle bg-surface px-4 py-3 lg:px-6">
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-meta text-text-secondary">
        <StatusLabel status={task.status} />
        <MetaSep />
        <span className="font-medium text-text-primary">{repoLabel}</span>
        <MetaSep />
        <span>{task.workflow_name}</span>
        {task.model_preset && (
          <>
            <MetaSep />
            <span className="font-mono">{task.model_preset}</span>
          </>
        )}
        <MetaSep />
        <span className="font-mono text-text-muted">{task.current_stage}</span>
        {prLink && (
          <>
            <MetaSep />
            <a
              href={prLink.href}
              target="_blank"
              rel="noopener noreferrer"
              className="rounded-control font-mono underline underline-offset-2 transition-colors duration-150 ease-kb hover:text-text-primary active:opacity-70"
            >
              {prLink.label}
            </a>
          </>
        )}
      </div>

      <div className="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1 font-mono text-meta text-text-secondary">
        <span className="num">{formatCostUsd(task.total_cost_usd)}</span>
        <MetaSep />
        <span className="num">{formatTokensCompact(totalTokens)}</span>
        <MetaSep />
        <span className="num">{formatDurationSec(totalDurationSec)}</span>
        <MetaSep />
        <span className="num">{stepRuns.length} pasos</span>
        <MetaSep />
        <span className="num text-text-muted">{formatRelativeTime(task.updated_at, now)}</span>
      </div>
    </div>
  );
}
