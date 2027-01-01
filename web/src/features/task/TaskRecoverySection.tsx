import { useState } from "react";
import type {
  CallBudget,
  MetaResponse,
  TaskRecord,
  TaskRetryDiagnostics,
} from "@/api/types";
import { formatCostUsd } from "@/features/attention/time";
import { useContinueTask, useParkTask, useTaskRetryPlan } from "@/hooks/useTaskDetail";
import { Button } from "@/ui/Button";
import { Disclosure } from "@/ui/Disclosure";
import { MetaSep, Section } from "@/ui/Layout";
import { errorMessage } from "@/ui/States";
import { SignalGlyph, SignalLabel } from "@/ui/Status";
import { explainTaskFailure } from "./failureExplain";
import { ResolveTaskSheet } from "./ResolveTaskSheet";
import { RetryTaskSheet } from "./RetryTaskSheet";

function formatAttempts(attempts: Record<string, number>): string {
  const entries = Object.entries(attempts);
  if (entries.length === 0) return "0";
  return entries.map(([stage, count]) => `${stage}: ${count}`).join(" · ");
}

export function TaskRecoverySection({
  task,
  initialDiagnostics,
  meta,
  budget,
}: {
  task: TaskRecord;
  initialDiagnostics?: TaskRetryDiagnostics | null;
  meta?: MetaResponse;
  budget?: CallBudget | null;
}) {
  const [retryOpen, setRetryOpen] = useState(false);
  const [resolveOpen, setResolveOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [parkError, setParkError] = useState<string | null>(null);
  const [continueError, setContinueError] = useState<string | null>(null);
  const isRecoverable = task.status === "FAILED" || task.status === "CANCELLED";
  const isCancelled = task.status === "CANCELLED";
  const planQuery = useTaskRetryPlan(task.task_id, isRecoverable);
  const parkMutation = useParkTask(task.task_id);
  const continueMutation = useContinueTask(task.task_id);

  if (!isRecoverable) {
    return null;
  }

  const diagnostics = planQuery.data ?? initialDiagnostics ?? null;
  if (!diagnostics) {
    return null;
  }

  const { recoverable_changes: changes, integrity } = diagnostics;
  const totalFiles = changes.changed_files.length;
  const untrackedCount = changes.untracked_files.length;
  const explained = explainTaskFailure(diagnostics);
  const pause = diagnostics.pause ?? null;
  const tone = diagnostics.parked || isCancelled || pause ? "attention" : "fail";

  async function handlePark(reason = "Pospuesta desde kband") {
    setParkError(null);
    try {
      await parkMutation.mutateAsync({
        reason,
        requested_by: "kband",
      });
    } catch (err) {
      setParkError(errorMessage(err));
    }
  }

  async function handleContinue() {
    setContinueError(null);
    try {
      await continueMutation.mutateAsync({ requested_by: "web:operator" });
    } catch (err) {
      setContinueError(errorMessage(err));
    }
  }

  return (
    <Section
      id="thread-recovery"
      title="Recuperación"
      tone={tone}
    >
      <div className="flex flex-col gap-3 border-b border-border-subtle px-4 py-3 lg:px-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <SignalLabel tone={tone}>
              {diagnostics.parked
                ? "Pospuesta · Recuperable"
                : pause
                  ? `En pausa en ${pause.stage}`
                  : isCancelled
                    ? `Cancelada en ${diagnostics.failed_stage}`
                    : `Fallo en ${diagnostics.failed_stage}`}
            </SignalLabel>
            <MetaSep />
            <span className="font-mono text-meta text-text-muted">
              causa: {diagnostics.failure_cause}
            </span>
          </div>
          <span className="num font-mono text-meta text-text-secondary">
            {diagnostics.total_attempts} intentos · {formatCostUsd(diagnostics.total_cost_usd)}
          </span>
        </div>

        <div className="space-y-1.5">
          <p className="text-body font-medium text-text-primary lg:text-dense">
            {explained.headline}
          </p>
          <p className="text-dense wrap-anywhere text-text-secondary">{explained.summary}</p>
          {explained.highlights.length > 0 && (
            <ul className="space-y-1 border-l-2 border-border-strong pl-3">
              {explained.highlights.map((item, idx) => (
                <li key={`${idx}-${item}`} className="text-meta wrap-anywhere text-text-primary">
                  {item}
                </li>
              ))}
            </ul>
          )}
          <p className="text-meta wrap-anywhere text-text-secondary">
            <span className="font-medium text-text-primary">Siguiente paso:</span>{" "}
            {explained.nextStep}
          </p>
          {explained.technicalDetail && (
            <Disclosure
              summary="Ver detalle técnico completo"
              open={detailsOpen}
              onOpenChange={setDetailsOpen}
            >
              <pre className="mt-1.5 overflow-x-auto rounded-control border border-border-subtle bg-surface-subtle p-3 font-mono text-mono whitespace-pre-wrap wrap-anywhere text-text-secondary">
                {explained.technicalDetail}
              </pre>
            </Disclosure>
          )}
        </div>

        <dl className="grid grid-cols-1 gap-y-1.5 text-meta text-text-secondary sm:grid-cols-2 sm:gap-x-6">
          <div>
            <dt className="inline font-mono text-text-muted">Intentos previos: </dt>
            <dd className="num inline font-mono text-text-primary">
              {formatAttempts(diagnostics.previous_attempts)}
            </dd>
          </div>
          <div>
            <dt className="inline font-mono text-text-muted">Evidencias: </dt>
            <dd className="inline text-text-primary">
              {diagnostics.evidence_summary}
              {diagnostics.evidence_stale ? " (obsoleta)" : ""}
            </dd>
          </div>
          <div>
            <dt className="inline font-mono text-text-muted">Rama / Worktree: </dt>
            <dd className="inline font-mono text-text-primary">
              {changes.branch_name ?? "sin rama"} · {integrity.worktree_exists ? "disponible" : "ausente"}
            </dd>
          </div>
          <div>
            <dt className="inline font-mono text-text-muted">Cambios recuperables: </dt>
            <dd className="num inline font-mono text-text-primary">
              {totalFiles} archivo(s) ({untrackedCount} sin seguimiento)
              {changes.spec_files.length > 0 ? ` · ${changes.spec_files.length} spec/plan` : ""}
            </dd>
          </div>
        </dl>

        {diagnostics.parked_reason && (
          <p className="text-meta text-signal-attention">
            Aparcamento: {diagnostics.parked_reason}
          </p>
        )}

        {integrity.issues.length > 0 && (
          <div className="flex items-start gap-2 text-meta text-signal-attention">
            <SignalGlyph tone="attention" className="mt-0.5 shrink-0" />
            <div className="min-w-0">
              {integrity.issues.map((issue) => (
                <p key={issue}>{issue}</p>
              ))}
            </div>
          </div>
        )}

        {diagnostics.dependency_error && (
          <p role="alert" className="text-meta text-signal-fail">
            {diagnostics.dependency_error}
          </p>
        )}

        {parkError && (
          <p role="alert" className="text-meta text-signal-fail">
            {parkError}
          </p>
        )}

        {pause && (
          <div className="space-y-2">
            <p className="text-dense wrap-anywhere text-text-secondary">
              {pause.kind === "call_budget"
                ? "Se agotó el límite de llamadas de la tarea. Conserva todo el trabajo."
                : pause.explanation}
            </p>
            {(budget || pause.calls_used != null || pause.calls_remaining != null) && (
              <p className="num font-mono text-meta text-text-primary">
                Usadas: {budget?.used ?? pause.calls_used ?? 0} de{" "}
                {budget?.limit ?? pause.calls_limit ?? 0} llamadas · Faltan:{" "}
                {budget?.remaining ?? pause.calls_remaining ?? 0}
              </p>
            )}
            <dl className="space-y-1.5 text-meta text-text-secondary">
              {pause.options.map((option) => (
                <div key={option.id}>
                  <dt className="inline font-medium text-text-primary">{option.label}: </dt>
                  <dd className="inline">{option.description}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}

        {continueError && (
          <p role="alert" className="text-meta text-signal-fail">
            {continueError}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-2 pt-1">
          {pause ? (
            <Button
              variant="primary"
              size="sm"
              busy={continueMutation.isPending}
              disabled={!diagnostics.can_retry}
              onClick={() => void handleContinue()}
            >
              {pause.kind === "call_budget" ? "Continuar con 5 más" : "Continuar"}
            </Button>
          ) : (
            <Button
              variant="primary"
              size="sm"
              onClick={() => setRetryOpen(true)}
            >
              Reintentar tarea
            </Button>
          )}
          {pause && !diagnostics.parked && (
            <Button
              variant="secondary"
              size="sm"
              busy={parkMutation.isPending}
              onClick={() => void handlePark("Dejarla aquí desde kband")}
            >
              Dejarla aquí
            </Button>
          )}
          {!pause && !diagnostics.parked && (
            <Button
              variant="secondary"
              size="sm"
              busy={parkMutation.isPending}
              onClick={() => void handlePark()}
            >
              Aparcar trabajo
            </Button>
          )}
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setResolveOpen(true)}
          >
            {pause ? "Rescatar con un commit" : "Marcar resuelta"}
          </Button>
        </div>
      </div>

      <RetryTaskSheet
        open={retryOpen}
        onClose={() => setRetryOpen(false)}
        taskId={task.task_id}
        diagnostics={diagnostics}
        meta={meta}
        workflowName={task.workflow_name}
        enableRefuter={task.enable_refuter}
      />
      <ResolveTaskSheet
        open={resolveOpen}
        onClose={() => setResolveOpen(false)}
        taskId={task.task_id}
      />
    </Section>
  );
}
