import { useId, useState } from "react";
import { ChevronRight } from "lucide-react";
import { Link } from "react-router";
import type { StepRunRecord } from "@/api/types";
import type { SignalTone } from "@/domain/status";
import { AttentionBlock } from "@/features/attention/AttentionBlock";
import { formatCostUsd, formatElapsed, useNowMs } from "@/features/attention/time";
import { getWorkflowStages, resolveRepoAlias } from "@/hooks/useMeta";
import { TaskConversations } from "@/features/chat/Conversations";
import { Prose } from "@/features/chat/Prose";
import { useStepRunOutput, useTaskAskHistory } from "@/hooks/useTaskDetail";
import type { NotificationSsePayload } from "@/realtime/events";
import { useRealtimeEvents } from "@/realtime/RealtimeProvider";
import { useTaskStream } from "@/realtime/useTaskStream";
import { ConsoleBlock, Disclosure } from "@/ui/Disclosure";
import { MetaSep, Row, RowList, Section } from "@/ui/Layout";
import { ProgressLine } from "@/ui/ProgressLine";
import { EmptyState, errorMessage, SkeletonBar } from "@/ui/States";
import { SignalGlyph, SignalLabel } from "@/ui/Status";
import { AuditReportView } from "./AuditReportView";
import { DeliverySummary } from "./DeliverySummary";
import { parseAuditReport } from "./parseAuditReport";
import {
  partitionThreadSteps,
  shouldCollapseContextBrief,
} from "./threadSteps";
import { DualComposer } from "./DualComposer";
import { TaskRecoverySection } from "./TaskRecoverySection";
import { CallBudgetSection } from "./CallBudgetSection";
import { useTaskDetailContext } from "./TaskDetailLayout";

const ACCEPTANCE_DISAGREEMENT = "Acceptance passed. Independent review needs a human decision.";

function acceptanceOutcome(status: string): { tone: SignalTone; label: string } {
  switch (status.toLowerCase()) {
    case "pass":
      return { tone: "pass", label: "Cumple" };
    case "fail":
      return { tone: "fail", label: "Incumple" };
    case "error":
      return { tone: "attention", label: "Error de ejecución" };
    default:
      return { tone: "idle", label: "Estado desconocido" };
  }
}

function stepTone(run: StepRunRecord): SignalTone {
  const normalized = run.status.toLowerCase();
  if (normalized === "success" || normalized === "completed" || (normalized === "" && run.exit_code === 0)) {
    return "pass";
  }
  if (normalized === "failed" || normalized === "error" || run.exit_code !== 0) {
    return "fail";
  }
  return "idle";
}

function failureCauseLabel(
  cause: StepRunRecord["failure_cause"],
): { tone: SignalTone; label: string } | null {
  if (cause === "infrastructure") {
    return { tone: "attention", label: "Fallo del entorno" };
  }
  if (cause === "checks") {
    return { tone: "fail", label: "Comprobación fallida" };
  }
  return null;
}

function LiveThreadSection() {
  const { detail, meta } = useTaskDetailContext();
  const task = detail.task;
  const [consoleOpen, setConsoleOpen] = useState(false);
  const [sseOverride, setSseOverride] = useState<{
    stageId: string;
    completed: boolean;
    baseStage: string;
  } | null>(null);
  const nowMs = useNowMs(1000);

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

  const { lines } = useTaskStream(task.task_id, consoleOpen);
  const stages = getWorkflowStages(task.workflow_name, meta);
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
    <Section id="thread-live" title="En curso" tone="running">
      <Row
        className="border-b-0"
        leading={<SignalGlyph tone="running" active />}
        title={`Etapa ${displayStage}`}
        meta={
          <>
            <span>{task.workflow_name}</span>
            {totalSteps > 0 && currentStep > 0 && (
              <>
                <MetaSep />
                <span className="num font-mono text-text-primary">
                  {currentStep}/{totalSteps}
                </span>
              </>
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
    </Section>
  );
}

/** Text of an agent. It keeps its line breaks and wraps long words. */
function AgentText({ text }: { text: string }) {
  return (
    <div className="min-w-0 wrap-anywhere [&_p]:whitespace-pre-line">
      <Prose text={text} />
    </div>
  );
}

function StepOutputDetail({
  taskId,
  stepId,
  isCommand,
}: {
  taskId: string;
  stepId: number;
  /** The console prints lines, not Markdown. */
  isCommand: boolean;
}) {
  const [open, setOpen] = useState(false);
  // Markdown can hide a line or change a character. The original is one tap away.
  const [original, setOriginal] = useState(false);
  const regionId = useId();
  const detail = useStepRunOutput(taskId, stepId, open);
  const output = detail.data?.output ?? "";
  const auditReport = !isCommand ? parseAuditReport(output) : null;
  return (
    <div className="mt-2 min-w-0">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={regionId}
        onClick={() => setOpen((value) => !value)}
        className="inline-flex min-h-touch items-center gap-1 rounded-control text-meta text-text-muted transition-colors duration-150 ease-kb hover:text-text-primary active:opacity-70"
      >
        <ChevronRight
          aria-hidden="true"
          className={`size-3.5 transition-transform duration-200 ease-kb ${open ? "rotate-90" : ""}`}
          strokeWidth={1.5}
        />
        <span>{open ? "Ocultar detalle completo" : "Ver detalle completo"}</span>
      </button>
      <div
        id={regionId}
        role="region"
        aria-label="Detalle completo de la etapa"
        hidden={!open}
        className="mt-1 min-w-0"
      >
        {open &&
          (detail.isPending ? (
            <div role="status" aria-busy="true" className="min-w-0 space-y-2">
              <p className="text-dense text-text-muted">Cargando detalle…</p>
              <SkeletonBar className="w-3/4" />
            </div>
          ) : detail.isError ? (
            <div role="alert" data-state="error" className="flex min-w-0 flex-col items-start gap-1">
              <p className="inline-flex items-center gap-2 text-body font-medium text-text-primary lg:text-dense">
                <SignalGlyph tone="fail" />
                No se pudo cargar el detalle
              </p>
              <p className="max-w-reading break-words text-dense text-text-secondary">
                {errorMessage(detail.error)}
              </p>
              <button
                type="button"
                onClick={() => void detail.refetch()}
                className="mt-1 inline-flex min-h-touch items-center rounded-control border border-border-strong px-3 text-dense text-text-primary transition-colors duration-150 ease-kb hover:bg-surface-subtle active:opacity-70 lg:text-meta"
              >
                Reintentar
              </button>
            </div>
          ) : output.trim() === "" ? (
            <EmptyState
              compact
              title="Sin salida completa"
              description="La etapa no guardó texto de detalle."
            />
          ) : (
            <>
              {!isCommand && (
                <button
                  type="button"
                  aria-pressed={original}
                  onClick={() => setOriginal((value) => !value)}
                  className="inline-flex min-h-touch items-center text-meta text-text-muted underline transition-colors duration-150 ease-kb hover:text-text-primary active:opacity-70"
                >
                  Ver texto original
                </button>
              )}
              {isCommand || original ? (
                <pre className="rounded-control border border-border-strong bg-surface-subtle p-3 font-mono text-mono whitespace-pre-wrap wrap-anywhere text-text-secondary">
                  {output}
                </pre>
              ) : auditReport ? (
                <AuditReportView report={auditReport} />
              ) : (
                <AgentText text={output} />
              )}
            </>
          ))}
      </div>
    </div>
  );
}

function StepHistoryRow({ run, taskId }: { run: StepRunRecord; taskId: string }) {
  if (run.runner === "acceptance") {
    const outcome = acceptanceOutcome(run.status);
    return (
      <li className="min-w-0">
        <Row
          title={run.attempt > 1 ? `Aceptación · intento ${run.attempt}` : "Aceptación"}
          meta={
            <>
              <SignalLabel tone={outcome.tone}>{outcome.label}</SignalLabel>
              <MetaSep />
              <Link
                to="../evidence"
                relative="path"
                className="rounded-control underline underline-offset-2 transition-colors duration-150 ease-kb hover:text-text-primary"
              >
                Último recibo en Evidencias
              </Link>
            </>
          }
          trailing={<span className="num font-mono">{run.duration_sec.toFixed(1)}s</span>}
        />
      </li>
    );
  }
  const hasDetail = Boolean(
    run.summary ||
      run.error ||
      run.has_full_output ||
      run.summary_truncated,
  );
  const modelTag = [run.runner, run.model].filter(Boolean).join(" / ");
  const failureCause = failureCauseLabel(run.failure_cause);
  return (
    <li className="min-w-0 border-b border-border-subtle">
      <Row
        className="border-b-0"
        leading={<SignalGlyph tone={stepTone(run)} />}
        title={
          run.attempt > 1 ? `${run.stage_id} · intento ${run.attempt}` : run.stage_id
        }
        meta={
          <>
            {run.role && <span>{run.role}</span>}
            {run.role && modelTag && <MetaSep />}
            {modelTag && <span className="font-mono">{modelTag}</span>}
            {(run.role || modelTag) && <MetaSep />}
            <span className="num font-mono">exit {run.exit_code}</span>
            {failureCause && (
              <>
                <MetaSep />
                <SignalLabel tone={failureCause.tone}>
                  {failureCause.label}
                </SignalLabel>
              </>
            )}
            {run.cost_usd > 0 && (
              <>
                <MetaSep />
                <span className="num font-mono">{formatCostUsd(run.cost_usd)}</span>
              </>
            )}
          </>
        }
        trailing={
          <span className="num font-mono">{run.duration_sec.toFixed(1)}s</span>
        }
      />
      {hasDetail && (
        <div className="min-w-0 px-4 pb-3 pl-10 lg:px-6 lg:pl-12">
          {run.summary && (
            <AgentText text={run.summary} />
          )}
          {run.error && (
            <p className="mt-1 break-words font-mono text-mono text-signal-fail">
              {run.error}
            </p>
          )}
          {run.summary_truncated && (
            <p className="mt-1 flex min-w-0 items-start gap-1.5 text-meta text-signal-attention">
              <SignalGlyph
                tone="attention"
                className="mt-0.5 shrink-0"
              />
              <span className="wrap-anywhere">
                Recorte histórico: la salida completa de esta etapa no se conservó.
              </span>
            </p>
          )}
          {run.has_full_output && (
            <StepOutputDetail
              taskId={taskId}
              stepId={run.id}
              isCommand={(run.runner ?? "").endsWith("_checker")}
            />
          )}
        </div>
      )}
    </li>
  );
}

function ContextBriefDisclosure({ brief }: { brief: string }) {
  const [open, setOpen] = useState(false);
  return (
    <Disclosure
      summary="Ver contexto del encargo"
      open={open}
      onOpenChange={setOpen}
    >
      <div className="pt-2">
        <AgentText text={brief} />
      </div>
    </Disclosure>
  );
}

function StepHistoryGroup({
  summary,
  label,
  runs,
  taskId,
}: {
  summary: string;
  label: string;
  runs: readonly StepRunRecord[];
  taskId: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border-b border-border-subtle px-4 py-1.5 lg:px-6">
      <Disclosure summary={summary} open={open} onOpenChange={setOpen}>
        <div className="pt-1">
          <RowList label={label}>
            {runs.map((run) => (
              <StepHistoryRow key={run.id} run={run} taskId={taskId} />
            ))}
          </RowList>
        </div>
      </Disclosure>
    </div>
  );
}

/**
 * Task detail `Hilo` subtab: pending ADR/approval block, live execution state,
 * failure alert, chronological `step_runs`, in-memory `/ask` Q&A exchanges,
 * and sticky bottom `DualComposer`.
 */
export function ThreadTab() {
  const { detail, meta } = useTaskDetailContext();
  const task = detail.task;
  const stepRuns = detail.step_runs.filter((run) => run.runner !== "acceptance_policy");
  const partitionedSteps = partitionThreadSteps(stepRuns);
  const askHistory = useTaskAskHistory(task.task_id);

  const pendingDecision = task.pending_decision ?? detail.pending_decision;
  const taskForAttention = pendingDecision ? { ...task, pending_decision: pendingDecision } : task;
  const needsAttention = task.status === "AWAITING_APPROVAL" || pendingDecision !== null;
  const acceptanceDisagreement = task.status === "AWAITING_APPROVAL"
    && task.error?.startsWith(ACCEPTANCE_DISAGREEMENT);
  const review = acceptanceDisagreement ? task.error?.slice(ACCEPTANCE_DISAGREEMENT.length).trim() : "";
  const repoLabel = resolveRepoAlias(task.repo_path, meta?.repos);
  const verification = detail.verification_evidence ?? task.verification_evidence;
  const showDeliverySummary =
    task.status === "COMPLETED" &&
    (detail.approval_summary != null || verification != null || Boolean(task.pr_url));

  return (
    <div className="flex min-w-0 flex-1 flex-col">
      <div className="min-w-0 flex-1">
        {needsAttention && (
          <Section
            id="thread-attention"
            title="Requiere tu atención"
            tone="attention"
          >
            {acceptanceDisagreement && (
              <div className="flex items-start gap-3 border-b border-border-subtle px-4 py-3 lg:px-6">
                <SignalGlyph tone="attention" className="mt-1 shrink-0" />
                <div className="min-w-0">
                  <p className="text-body font-medium text-text-primary lg:text-dense">
                    Discrepancia entre aceptación y auditoría
                  </p>
                  <p className="text-dense text-text-secondary">
                    La aceptación funcional se superó. La revisión independiente requiere una decisión.
                  </p>
                  {review && (
                    <div className="mt-2">
                      <AgentText text={review} />
                    </div>
                  )}
                </div>
              </div>
            )}
            <AttentionBlock
              task={taskForAttention}
              detail={detail}
              repoLabel={repoLabel}
              showHeaderLink={false}
            />
          </Section>
        )}

        {task.status === "RUNNING" && <LiveThreadSection />}

        {showDeliverySummary && <DeliverySummary detail={detail} />}

        <TaskConversations taskId={task.task_id} />

        <CallBudgetSection budget={detail.call_budget} />

        <TaskRecoverySection
          task={task}
          initialDiagnostics={detail.retry_diagnostics}
          meta={meta}
          budget={detail.call_budget}
        />

        {task.error && !acceptanceDisagreement && (
          <div
            role="alert"
            className="flex min-w-0 items-start gap-3 border-b border-border-subtle bg-surface px-4 py-3 lg:px-6"
          >
            <SignalGlyph tone="fail" className="mt-1 shrink-0" />
            <div className="min-w-0 flex-1">
              <p className="text-body font-medium text-text-primary lg:text-dense">
                Ejecución detenida con error
              </p>
              <p className="mt-0.5 break-words font-mono text-mono text-text-secondary">
                {task.error}
              </p>
            </div>
          </div>
        )}

        {detail.order_change && (
          <Section id="thread-order-change" title="La ficha ha cambiado" tone="attention">
            <div className="flex flex-col gap-2 border-b border-border-subtle px-4 py-3 lg:px-6">
              <p className="text-dense text-text-secondary">
                La tarea sigue con el texto que se congeló al encolarla.
              </p>
              <pre className="overflow-x-auto whitespace-pre-wrap break-words rounded-control border border-border-strong bg-surface-subtle p-3 font-mono text-mono text-text-primary">
                {detail.order_change}
              </pre>
            </div>
          </Section>
        )}

        {task.context_brief && (
          <Section id="thread-context" title="Contexto">
            <div className="border-b border-border-subtle px-4 py-3 lg:px-6">
              {shouldCollapseContextBrief(task.context_brief) ? (
                <ContextBriefDisclosure
                  key={task.task_id}
                  brief={task.context_brief}
                />
              ) : (
                <AgentText text={task.context_brief} />
              )}
            </div>
          </Section>
        )}

        <Section id="thread-steps" title="Historial de etapas" count={stepRuns.length}>
          {stepRuns.length === 0 ? (
            <EmptyState
              compact
              title="Sin etapas ejecutadas todavía"
              description="Los pasos del workflow aparecerán aquí en orden cronológico."
            />
          ) : (
            <>
              <RowList label="Historial de etapas">
                {partitionedSteps.main.map((run) => (
                  <StepHistoryRow key={run.id} run={run} taskId={task.task_id} />
                ))}
              </RowList>
              {partitionedSteps.supersededRetries.length > 0 && (
                <StepHistoryGroup
                  key={`${task.task_id}-superseded`}
                  summary={`Reintentos anteriores superados (${partitionedSteps.supersededRetries.length})`}
                  label="Reintentos anteriores superados"
                  runs={partitionedSteps.supersededRetries}
                  taskId={task.task_id}
                />
              )}
              {partitionedSteps.internal.length > 0 && (
                <StepHistoryGroup
                  key={`${task.task_id}-internal`}
                  summary={`Actividad interna (${partitionedSteps.internal.length})`}
                  label="Actividad interna"
                  runs={partitionedSteps.internal}
                  taskId={task.task_id}
                />
              )}
            </>
          )}
        </Section>

        {askHistory.length > 0 && (
          <Section id="thread-ask" title="Consultas" count={askHistory.length}>
            <div className="min-w-0">
              {askHistory.map((item) => (
                <article
                  key={item.id}
                  className="flex min-w-0 flex-col gap-2 border-b border-border-subtle px-4 py-3 lg:px-6"
                >
                  <p className="text-body font-medium text-text-primary lg:text-dense">
                    {item.question}
                  </p>
                  <AgentText text={item.answer} />
                  <p className="num font-mono text-meta text-text-muted">
                    {[item.runner, item.model].filter(Boolean).join(" / ")} ·{" "}
                    {formatCostUsd(item.cost_usd)}
                  </p>
                </article>
              ))}
            </div>
          </Section>
        )}
      </div>

      <DualComposer task={task} meta={meta} />
    </div>
  );
}
