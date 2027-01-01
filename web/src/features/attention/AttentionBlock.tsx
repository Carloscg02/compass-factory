import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { ApiError } from "@/api/client";
import { artifactUrl } from "@/api/endpoints";
import { queryKeys } from "@/api/keys";
import type {
  ApprovalSummary,
  ArtifactItem,
  ExplainedRiskRule,
  MergeGovernanceReceipt,
  TaskDetailResponse,
  TaskRecord,
  VerificationEvidence,
} from "@/api/types";
import type { SignalTone } from "@/domain/status";
import { ImageViewer } from "@/features/evidence/ImageViewer";
import { MediaCaption } from "@/features/evidence/MediaCaption";
import { MediaPreview } from "@/features/evidence/MediaPreview";
import { groupRiskRules } from "@/features/evidence/riskRules";
import { useTask } from "@/hooks/useTaskDetail";
import { useApproveTask, useDecideTask } from "@/hooks/useTasks";
import { Button, ButtonLink } from "@/ui/Button";
import { Disclosure } from "@/ui/Disclosure";
import { TextField } from "@/ui/Field";
import { MetaSep } from "@/ui/Layout";
import { OptionRows, type OptionRow } from "@/ui/OptionRows";
import { ErrorState, SkeletonRows, errorMessage } from "@/ui/States";
import { SignalGlyph } from "@/ui/Status";
import { parsePrLink } from "@/features/task/prLink";
import { formatRelativeTime, useNowMs } from "./time";

const IMAGE_EXT_RE = /\.(png|webp|jpe?g|gif)$/i;

function isImageArtifact(item: ArtifactItem): boolean {
  return (
    IMAGE_EXT_RE.test(item.path) ||
    Boolean(item.mime_type && item.mime_type.toLowerCase().startsWith("image/"))
  );
}

function splitOption(raw: string, index: number): OptionRow<number> {
  const match = /^(.*?)\s+\(([^()]{8,})\)\s*$/.exec(raw);
  if (match) {
    return { value: index + 1, title: match[1], description: match[2] };
  }
  return { value: index + 1, title: raw };
}

function GroupedTamperingRules({ rules }: { rules: readonly ExplainedRiskRule[] }) {
  const [open, setOpen] = useState(false);
  return (
    <Disclosure summary={`Ver detalle (${rules.length})`} open={open} onOpenChange={setOpen}>
      <ul className="mt-1 space-y-1">
        {rules.map((rule, index) => (
          <li
            key={`${rule.code}-${index}`}
            className="min-w-0 border-t border-border-subtle pt-1 text-meta text-text-secondary first:border-t-0 first:pt-0"
          >
            <span className="wrap-anywhere text-text-primary">{rule.explanation}</span>{" "}
            <span className="font-mono wrap-anywhere text-text-muted">({rule.code})</span>
          </li>
        ))}
      </ul>
    </Disclosure>
  );
}

function fallbackSummary(task: TaskRecord, detail: TaskDetailResponse): ApprovalSummary {
  const verification = detail.verification_evidence ?? task.verification_evidence;
  const checks = verification?.checks ?? [];
  const passed = checks.filter((c) => c.passed).map((c) => c.command);
  const failed = checks.filter((c) => !c.passed).map((c) => c.command);
  const total = checks.length;
  const checksSummary =
    total === 0
      ? "Sin comprobaciones registradas"
      : failed.length === 0
        ? `${passed.length}/${total} ${total === 1 ? "comprobación superada" : "comprobaciones superadas"}`
        : `${passed.length}/${total} superadas · ${failed.length} ${failed.length === 1 ? "fallida" : "fallidas"}`;
  const riskLevel = verification?.risk_level ?? null;
  const riskLabel =
    riskLevel === "high_risk"
      ? "Riesgo alto · requiere revisión humana"
      : riskLevel === "low_risk"
        ? "Riesgo bajo"
        : "Sin clasificación de riesgo";

  return {
    change_summary: `${task.title} — Falta el detalle del cambio registrado.`,
    change_summary_missing: true,
    risk_level: riskLevel,
    risk_label: riskLabel,
    risk_rules: (verification?.triggered_risk_rules ?? []).map((code) => ({
      code,
      label: "Regla de riesgo",
      explanation: `Regla de riesgo activada: ${code}.`,
    })),
    checks: {
      total,
      passed_count: passed.length,
      failed_count: failed.length,
      passed_commands: passed,
      failed_commands: failed,
      summary: checksSummary,
    },
    tampering_flagged: Boolean(verification?.tampering.flagged),
    tampering_audit: null,
  };
}

function auditTone(status: string): SignalTone {
  if (status === "approved") return "pass";
  if (status === "changes_requested") return "fail";
  if (status === "escalated") return "attention";
  return "idle";
}

function governanceLabel(receipt: MergeGovernanceReceipt): string {
  if (!receipt.identity_verified || receipt.classification === "uncertain_identity") {
    return "Identidad del repositorio no verificada";
  }
  if (receipt.classification === "protected_repo") {
    return "Repositorio protegido (fábrica/arnés)";
  }
  if (receipt.classification === "protected_surface") {
    return "Superficie de gobernanza protegida";
  }
  return "Gobernanza verificada";
}

function governanceTone(receipt: MergeGovernanceReceipt): SignalTone {
  if (!receipt.identity_verified || receipt.classification === "uncertain_identity") {
    return "fail";
  }
  if (receipt.requires_human_merge_approval) {
    return "attention";
  }
  return "pass";
}

function MergeGovernanceNotice({ receipt }: { receipt: MergeGovernanceReceipt }) {
  const shortSha = receipt.candidate_head_sha
    ? receipt.candidate_head_sha.slice(0, 12)
    : null;
  const tone = governanceTone(receipt);
  return (
    <div
      aria-label="Gobernanza de fusión"
      className="border-b border-border-subtle px-4 py-2.5 lg:px-6"
    >
      <p className="font-mono text-meta uppercase text-text-muted">Gobernanza de fusión</p>
      <div className="mt-1 flex min-w-0 items-center gap-2">
        <SignalGlyph tone={tone} className="shrink-0" />
        <p className="text-dense font-medium text-text-primary">{governanceLabel(receipt)}</p>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-meta text-text-secondary">
        <span>
          Revisión candidata:{" "}
          <span
            className="font-mono text-text-primary"
            title={receipt.candidate_head_sha ?? undefined}
          >
            {shortSha ?? "sin confirmar"}
          </span>
        </span>
        {receipt.target_repo_identity && (
          <>
            <MetaSep />
            <span className="font-mono wrap-anywhere text-text-muted">
              {receipt.target_repo_identity}
            </span>
          </>
        )}
      </div>
      {receipt.requires_human_merge_approval && (
        <p className="mt-1 text-meta text-text-secondary">
          {!receipt.identity_verified
            ? "Fusión bloqueada hasta verificar la identidad del destino."
            : "Exige aprobación humana expresa para esta revisión; «Solo aprobar» no fusiona."}
        </p>
      )}
    </div>
  );
}

type RiskGateBriefingProps = {
  task: TaskRecord;
  detail: TaskDetailResponse;
};

function receiptMediaVersion(taskId: string, receipt: VerificationEvidence): string {
  return JSON.stringify([
    taskId,
    receipt.stage_id,
    receipt.attempt,
    receipt.recorded_at,
    receipt.candidate_digest,
    receipt.all_checks_passed,
    receipt.artifacts,
  ]);
}

function RiskGateBriefing({ task, detail }: RiskGateBriefingProps) {
  const [viewerState, setViewerState] = useState<{
    version: string;
    artifact: ArtifactItem;
  } | null>(null);
  const summary = detail.approval_summary ?? fallbackSummary(task, detail);
  const receipt = detail.verification_evidence;
  const receiptVersion = receipt ? receiptMediaVersion(task.task_id, receipt) : "";
  const isStale = detail.evidence_stale === true || receipt?.evidence_stale === true;
  const isHistorical = Boolean(receipt) && !receipt?.candidate_digest;
  const isValidEvidence =
    detail.evidence_stale === false &&
    Boolean(receipt) &&
    receipt?.evidence_stale !== true &&
    !isHistorical;
  const isUnknownValidity = !isStale && detail.evidence_stale !== false;

  const validImages: ArtifactItem[] =
    isValidEvidence && receipt
      ? (receipt.all_checks_passed
          ? receipt.artifacts
          : receipt.artifacts.map((art) => ({ ...art, diagnostic: true }))
        ).filter((art) => isImageArtifact(art) && Boolean(art.sha256))
      : [];

  const activeViewerArtifact =
    isValidEvidence && viewerState && viewerState.version === receiptVersion
      ? viewerState.artifact
      : null;

  const checksTone: SignalTone =
    isStale || isHistorical || isUnknownValidity || summary.checks.total === 0
      ? "idle"
      : summary.checks.failed_count === 0
        ? "pass"
        : "fail";

  const riskTone: SignalTone =
    summary.risk_level === "high_risk"
      ? "attention"
      : summary.risk_level === "low_risk" && isValidEvidence
        ? "pass"
        : "idle";

  const tamperingAudit = isValidEvidence ? summary.tampering_audit : null;
  const riskGroups = groupRiskRules(summary.risk_rules);
  const groupedTampering = riskGroups.tampering.length >= 2 ? riskGroups.tampering : [];
  const plainRiskRules = groupedTampering.length > 0 ? riskGroups.regular : summary.risk_rules;
  const prLink = parsePrLink(
    detail.merge_governance?.pr_url ??
      detail.verification_evidence?.merge_governance?.pr_url ??
      task.pr_url,
  );

  return (
    <div aria-label="Resumen de decisión" className="min-w-0">
      <div className="border-b border-border-subtle px-4 py-2.5 lg:px-6">
        <p className="font-mono text-meta uppercase text-text-muted">Qué cambió</p>
        <p className="mt-1 text-dense wrap-anywhere text-text-primary">{summary.change_summary}</p>
      </div>

      <div className="border-b border-border-subtle px-4 py-2.5 lg:px-6">
        <p className="font-mono text-meta uppercase text-text-muted">Por qué pide aprobación</p>
        <div className="mt-1 flex min-w-0 items-center gap-2">
          <SignalGlyph tone={riskTone} className="shrink-0" />
          <p className="text-dense font-medium text-text-primary">{summary.risk_label}</p>
        </div>
        {summary.risk_rules.length > 0 ? (
          <ul className="mt-1.5 space-y-1">
            {plainRiskRules.map((rule, index) => (
              <li key={`${rule.code}-${index}`} className="min-w-0 text-meta text-text-secondary">
                <span className="wrap-anywhere text-text-primary">{rule.explanation}</span>{" "}
                <span className="font-mono wrap-anywhere text-text-muted">({rule.code})</span>
              </li>
            ))}
            {groupedTampering.length > 0 && (
              <li className="min-w-0 text-meta text-text-secondary">
                <p>Cambios en pruebas detectados en {groupedTampering.length} casos.</p>
                <GroupedTamperingRules
                  key={`${task.task_id}-risk-rules`}
                  rules={groupedTampering}
                />
              </li>
            )}
          </ul>
        ) : (
          <p className="mt-1 text-meta text-text-secondary">
            Checkpoint de aprobación humana en etapa{" "}
            <span className="font-mono text-text-primary">{task.current_stage}</span>.
          </p>
        )}
      </div>

      <div className="border-b border-border-subtle px-4 py-2.5 lg:px-6">
        <p className="font-mono text-meta uppercase text-text-muted">Pruebas y auditoría</p>
        <div className="mt-1 flex min-w-0 items-center gap-2">
          <SignalGlyph tone={checksTone} className="shrink-0" />
          <p className="num text-dense text-text-primary">
            {isStale
              ? `${summary.checks.summary} (histórico)`
              : isUnknownValidity
                ? `${summary.checks.summary} (vigencia no confirmada)`
                : isHistorical
                  ? `${summary.checks.summary} (histórico sin huella)`
                  : summary.checks.summary}
          </p>
        </div>
        {summary.checks.failed_commands.length > 0 && (
          <p className="mt-1 font-mono text-meta wrap-anywhere text-signal-fail">
            Fallidas: {summary.checks.failed_commands.join(", ")}
          </p>
        )}
        {summary.tampering_flagged && (
          <div className="mt-2 space-y-1.5 border-t border-border-subtle pt-2">
            <div className="flex min-w-0 items-start gap-2">
              <SignalGlyph tone="fail" className="mt-0.5 shrink-0" />
              <p className="text-meta font-medium text-signal-fail">
                Aviso de cambios en pruebas detectado
              </p>
            </div>
            {tamperingAudit ? (
              <div className="flex min-w-0 items-start gap-2">
                <SignalGlyph tone={auditTone(tamperingAudit.status)} className="mt-0.5 shrink-0" />
                <div className="min-w-0">
                  <p
                    className={
                      tamperingAudit.status === "approved"
                        ? "text-meta font-medium text-signal-pass"
                        : "text-meta font-medium text-text-primary"
                    }
                  >
                    {tamperingAudit.label}
                  </p>
                  <p className="text-meta text-text-secondary">{tamperingAudit.detail}</p>
                </div>
              </div>
            ) : (
              <div className="flex min-w-0 items-start gap-2">
                <SignalGlyph tone="idle" className="mt-0.5 shrink-0" />
                <p className="text-meta text-text-secondary">
                  {isStale
                    ? "Evidencia desactualizada: el dictamen anterior no avala el candidato actual."
                    : isUnknownValidity
                      ? "Vigencia de evidencia no confirmada: el dictamen del Auditor no se muestra como vigente."
                      : isHistorical
                        ? "Evidencia histórica sin huella: el dictamen del Auditor no se muestra como vigente."
                        : "Dictamen del Auditor no disponible para este aviso."}
                </p>
              </div>
            )}
          </div>
        )}
      </div>

      {prLink && (
        <div className="border-b border-border-subtle px-4 py-2.5 lg:px-6">
          <p className="font-mono text-meta uppercase text-text-muted">Pull request</p>
          <a
            href={prLink.href}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-1 inline-flex min-h-touch items-center font-mono text-meta text-text-secondary underline underline-offset-2 transition-colors duration-150 ease-kb hover:text-text-primary active:opacity-70 lg:min-h-8"
          >
            {prLink.label}
          </a>
        </div>
      )}

      <div className="border-b border-border-subtle px-4 py-2.5 lg:px-6">
        <p className="font-mono text-meta uppercase text-text-muted">Capturas vigentes</p>
        {validImages.length > 0 ? (
          <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
            {validImages.map((art) => (
              <figure key={art.path} className="min-w-0">
                <MediaPreview>
                  {(onError) => (
                    <button
                      type="button"
                      aria-label={`Ampliar ${art.path}`}
                      onClick={() => setViewerState({ version: receiptVersion, artifact: art })}
                      className="block min-h-touch w-full overflow-hidden rounded-control border border-border-strong bg-surface-subtle transition-colors duration-150 ease-kb hover:bg-surface-subtle active:opacity-70"
                    >
                      <img
                        src={artifactUrl(task.task_id, art.path, art.sha256)}
                        loading="lazy"
                        alt={art.path}
                        onError={onError}
                        className="max-h-36 w-full object-contain"
                      />
                    </button>
                  )}
                </MediaPreview>
                <figcaption className="mt-1 text-meta text-text-secondary">
                  <p className="truncate font-mono">{art.path}</p>
                  <MediaCaption artifact={art} />
                </figcaption>
              </figure>
            ))}
          </div>
        ) : (
          <p className="mt-1 text-meta text-text-secondary">
            {isStale
              ? "Evidencia desactualizada: se ocultan las capturas hasta una nueva verificación."
              : isUnknownValidity
                ? "Vigencia de evidencia no confirmada: capturas omitidas."
                : isHistorical
                  ? "Evidencia histórica sin huella: las capturas no se muestran como vigentes."
                  : "Sin capturas vigentes registradas."}
          </p>
        )}
      </div>

      <ImageViewer
        taskId={task.task_id}
        artifact={activeViewerArtifact}
        onClose={() => setViewerState(null)}
      />
    </div>
  );
}

type AttentionBlockProps = {
  task: TaskRecord;
  detail?: TaskDetailResponse;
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
  detail,
  repoLabel,
  showHeaderLink = false,
}: AttentionBlockProps) {
  const [selectedOption, setSelectedOption] = useState<number | null>(null);
  const [note, setNote] = useState("");
  const queryClient = useQueryClient();
  const decideMutation = useDecideTask();
  const approveMutation = useApproveTask();

  const decision = task.pending_decision;
  const now = useNowMs(60_000);
  const isIntermediateSpecPause =
    task.pause_after_spec &&
    (task.current_stage === "spec" || task.current_stage === "explore");
  const isRiskGate = !decision && task.current_stage === "risk_gate";
  const isFinalPrApproval =
    task.current_stage === "risk_gate" ||
    (Boolean(task.pr_url) && !isIntermediateSpecPause);

  const detailQuery = useTask(task.task_id, { enabled: isRiskGate && !detail });
  const hasDetailError = !detail && detailQuery.isError;
  const resolvedDetail = detail ?? (detailQuery.isError ? null : (detailQuery.data ?? null));
  const mergeGovernance =
    resolvedDetail?.merge_governance ??
    resolvedDetail?.verification_evidence?.merge_governance ??
    task.verification_evidence?.merge_governance ??
    null;
  const expectedRevision = mergeGovernance?.candidate_head_sha ?? undefined;
  const expectedPrUrl = mergeGovernance?.pr_url ?? task.pr_url ?? undefined;
  const isRevisionConflict =
    approveMutation.isError &&
    approveMutation.error instanceof ApiError &&
    approveMutation.error.status === 409;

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
    const openAnswer = options.length === 0;
    const mutation = openAnswer ? approveMutation : decideMutation;
    return (
      <article aria-label={`Decisión pendiente: ${task.title}`} className="min-w-0">
        {header}
        <div className="px-4 py-2 lg:px-6">
          <p className="text-body font-medium whitespace-pre-line wrap-anywhere text-text-primary lg:text-dense">
            {decision.summary}
          </p>
          {decision.affected_adrs.length > 0 && (
            <p className="mt-0.5 font-mono text-meta text-text-muted">
              {decision.affected_adrs.join(" · ")}
            </p>
          )}
        </div>
        {openAnswer ? (
          <div className="px-4 pt-1 lg:px-6">
            <TextField
              label="Tu respuesta"
              value={note}
              disabled={approveMutation.isPending}
              onChange={(event) => setNote(event.target.value)}
            />
          </div>
        ) : (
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
        )}
        <div className="flex flex-wrap items-center justify-end gap-2 border-b border-border-subtle px-4 py-3 lg:px-6">
          {mutation.isError && (
            <p role="alert" className="mr-auto text-meta text-signal-fail">
              {errorMessage(mutation.error)}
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
            disabled={openAnswer ? !note.trim() : selectedOption === null}
            busy={mutation.isPending}
            onClick={() => {
              if (openAnswer) {
                approveMutation.mutate({ taskId: task.task_id, note: note.trim() });
              } else if (selectedOption !== null) {
                decideMutation.mutate({ taskId: task.task_id, option: selectedOption });
              }
            }}
          >
            {openAnswer ? "Responder" : "Decidir"}
          </Button>
        </div>
      </article>
    );
  }

  return (
    <article aria-label={`Aprobación pendiente: ${task.title}`} className="min-w-0">
      {header}
      {mergeGovernance &&
        (mergeGovernance.requires_human_merge_approval || !mergeGovernance.identity_verified) && (
          <MergeGovernanceNotice receipt={mergeGovernance} />
        )}
      {isRiskGate ? (
        hasDetailError ? (
          <ErrorState
            title="No se pudo cargar el resumen de aprobación"
            error={detailQuery.error}
            onRetry={() => void detailQuery.refetch()}
          />
        ) : resolvedDetail ? (
          <RiskGateBriefing task={task} detail={resolvedDetail} />
        ) : (
          <SkeletonRows count={2} label="Cargando resumen de aprobación" />
        )
      ) : (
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
      )}
      <div className="px-4 pt-3 pb-3 lg:px-6">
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
          <div role="alert" className="mr-auto flex min-w-0 flex-wrap items-center gap-2">
            <p className="text-meta text-signal-fail">{errorMessage(approveMutation.error)}</p>
            {isRevisionConflict && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  approveMutation.reset();
                  void queryClient.invalidateQueries({ queryKey: queryKeys.task(task.task_id) });
                  void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
                }}
              >
                Recargar revisión
              </Button>
            )}
          </div>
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
                  expectedRevision,
                })
              }
            >
              Solo aprobar
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={
                approveMutation.isPending ||
                Boolean(mergeGovernance && !mergeGovernance.identity_verified)
              }
              busy={approveMutation.isPending && approveMutation.variables?.merge === true}
              onClick={() =>
                approveMutation.mutate({
                  taskId: task.task_id,
                  note: note.trim() || undefined,
                  merge: true,
                  expectedRevision,
                  expectedPrUrl,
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
                expectedRevision,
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
