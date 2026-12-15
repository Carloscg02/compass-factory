import { useState } from "react";
import { Link } from "react-router";
import type { TaskRecord } from "@/api/types";
import { useApproveTask, useDecideTask } from "@/hooks/useTasks";
import { Button, ButtonLink } from "@/ui/Button";
import { TextField } from "@/ui/Field";
import { MetaSep } from "@/ui/Layout";
import { OptionRows, type OptionRow } from "@/ui/OptionRows";
import { errorMessage } from "@/ui/States";
import { SignalGlyph } from "@/ui/Status";
import { formatRelativeTime, useNowMs } from "./time";

function splitOption(raw: string, index: number): OptionRow<number> {
  const match = /^(.*?)\s+\(([^()]{8,})\)\s*$/.exec(raw);
  if (match) {
    return { value: index + 1, title: match[1], description: match[2] };
  }
  return { value: index + 1, title: raw };
}

type AttentionBlockProps = {
  task: TaskRecord;
  repoLabel?: string;
  /** True inside Atención list (links to task detail); false inside ThreadTab. */
  showHeaderLink?: boolean;
};

/**
 * Clean canvas block for an ADR decision or approval checkpoint.
 * Zero cards or colored stripes (Anti-Carditis): everything sits on `surface`
 * separated by 1px `border-subtle` dividers. Reused in Atención and ThreadTab.
 */
export function AttentionBlock({
  task,
  repoLabel,
  showHeaderLink = false,
}: AttentionBlockProps) {
  const [selectedOption, setSelectedOption] = useState<number | null>(null);
  const [note, setNote] = useState("");
  const decideMutation = useDecideTask();
  const approveMutation = useApproveTask();

  const decision = task.pending_decision;
  const now = useNowMs(60_000);
  const isIntermediateSpecPause =
    task.pause_after_spec &&
    (task.current_stage === "spec" || task.current_stage === "explore");
  const isFinalPrApproval =
    task.current_stage === "risk_gate" ||
    (Boolean(task.pr_url) && !isIntermediateSpecPause);
  const header = showHeaderLink ? (
    <div className="flex min-w-0 items-baseline justify-between gap-3 px-4 pt-3 pb-1 lg:px-6">
      <div className="flex min-w-0 items-center gap-2.5">
        <SignalGlyph tone="attention" />
        <Link
          to={`/tasks/${encodeURIComponent(task.task_id)}/thread`}
          className="min-w-0 truncate text-body font-medium text-text-primary transition-colors duration-150 ease-kb hover:underline lg:text-dense"
        >
          {task.title}
        </Link>
      </div>
      <span className="flex shrink-0 items-center gap-1.5 text-meta text-text-muted">
        {repoLabel && <span>{repoLabel}</span>}
        {repoLabel && <MetaSep />}
        <span className="font-mono">{task.current_stage}</span>
        <MetaSep />
        <span className="num">{formatRelativeTime(task.updated_at, now)}</span>
      </span>
    </div>
  ) : null;

  if (decision) {
    const options = decision.options.map(splitOption);
    return (
      <article aria-label={`Decisión pendiente: ${task.title}`} className="min-w-0">
        {header}
        <div className="px-4 py-2 lg:px-6">
          <p className="text-body font-medium text-text-primary lg:text-dense">{decision.summary}</p>
          {decision.affected_adrs.length > 0 && (
            <p className="mt-0.5 font-mono text-meta text-text-muted">
              {decision.affected_adrs.join(" · ")}
            </p>
          )}
        </div>
        <OptionRows
          name={`adr-${task.task_id}`}
          legend={decision.summary}
          hideLegend
          numbered
          value={selectedOption}
          onChange={setSelectedOption}
          disabled={decideMutation.isPending}
          options={options}
        />
        <div className="flex flex-wrap items-center justify-end gap-2 border-b border-border-subtle px-4 py-3 lg:px-6">
          {decideMutation.isError && (
            <p role="alert" className="mr-auto text-meta text-signal-fail">
              {errorMessage(decideMutation.error)}
            </p>
          )}
          <ButtonLink
            to={`/tasks/${encodeURIComponent(task.task_id)}/thread?compose=feedback`}
            variant="ghost"
            size="sm"
          >
            Pedir cambios
          </ButtonLink>
          <Button
            variant="primary"
            size="sm"
            disabled={selectedOption === null}
            busy={decideMutation.isPending}
            onClick={() => {
              if (selectedOption !== null) {
                decideMutation.mutate({ taskId: task.task_id, option: selectedOption });
              }
            }}
          >
            Decidir
          </Button>
        </div>
      </article>
    );
  }

  return (
    <article aria-label={`Aprobación pendiente: ${task.title}`} className="min-w-0">
      {header}
      <p className="px-4 py-2 text-dense text-text-secondary lg:px-6">
        {isIntermediateSpecPause ? (
          "Pausa tras la especificación para revisar antes de construir."
        ) : (
          <>
            Checkpoint de aprobación en etapa{" "}
            <span className="font-mono text-text-primary">{task.current_stage}</span>.
          </>
        )}
      </p>
      <div className="px-4 pb-3 lg:px-6">
        <TextField
          label="Nota (opcional)"
          placeholder="Comentario de aprobación…"
          value={note}
          disabled={approveMutation.isPending}
          onChange={(event) => setNote(event.target.value)}
        />
      </div>
      <div className="flex flex-wrap items-center justify-end gap-2 border-b border-border-subtle px-4 py-3 lg:px-6">
        {approveMutation.isError && (
          <p role="alert" className="mr-auto text-meta text-signal-fail">
            {errorMessage(approveMutation.error)}
          </p>
        )}
        <ButtonLink
          to={`/tasks/${encodeURIComponent(task.task_id)}/thread?compose=feedback`}
          variant="ghost"
          size="sm"
        >
          Pedir cambios
        </ButtonLink>
        {isFinalPrApproval ? (
          <>
            <Button
              variant="secondary"
              size="sm"
              disabled={approveMutation.isPending}
              busy={approveMutation.isPending && approveMutation.variables?.merge === false}
              onClick={() =>
                approveMutation.mutate({
                  taskId: task.task_id,
                  note: note.trim() || undefined,
                  merge: false,
                })
              }
            >
              Solo aprobar
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={approveMutation.isPending}
              busy={approveMutation.isPending && approveMutation.variables?.merge === true}
              onClick={() =>
                approveMutation.mutate({
                  taskId: task.task_id,
                  note: note.trim() || undefined,
                  merge: true,
                })
              }
            >
              Aprobar y mergear
            </Button>
          </>
        ) : (
          <Button
            variant="primary"
            size="sm"
            busy={approveMutation.isPending}
            onClick={() =>
              approveMutation.mutate({
                taskId: task.task_id,
                note: note.trim() || undefined,
              })
            }
          >
            Aprobar
          </Button>
        )}
      </div>
    </article>
  );
}
