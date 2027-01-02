import { useState } from "react";
import { artifactUrl } from "@/api/endpoints";
import type {
  ArtifactItem,
  ExplainedRiskRule,
  VerificationEvidence,
} from "@/api/types";
import { useTaskDetailContext } from "@/features/task/TaskDetailLayout";
import { Disclosure } from "@/ui/Disclosure";
import { MetaSep, Row, RowList, Section } from "@/ui/Layout";
import { EmptyState } from "@/ui/States";
import { SignalGlyph, SignalLabel } from "@/ui/Status";
import { AcceptanceReceipt } from "./AcceptanceReceipt";
import { BaseRedReceipt } from "./BaseRedReceipt";
import { CriterionEvidence } from "./CriterionEvidence";
import { ImageViewer } from "./ImageViewer";
import { MediaCaption } from "./MediaCaption";
import { MediaPreview } from "./MediaPreview";
import { groupRiskRules } from "./riskRules";
import { VideoItem } from "./VideoItem";

const IMAGE_EXT_RE = /\.(png|webp|jpe?g|gif)$/i;
const VIDEO_EXT_RE = /\.(mp4|webm)$/i;

function isImageArtifact(item: ArtifactItem): boolean {
  return (
    IMAGE_EXT_RE.test(item.path) ||
    Boolean(item.mime_type && item.mime_type.toLowerCase().startsWith("image/"))
  );
}

function isVideoArtifact(item: ArtifactItem): boolean {
  return (
    VIDEO_EXT_RE.test(item.path) ||
    Boolean(item.mime_type && item.mime_type.toLowerCase().startsWith("video/"))
  );
}

function GroupedRuleDetails({ rules }: { rules: readonly ExplainedRiskRule[] }) {
  const [open, setOpen] = useState(false);
  return (
    <Disclosure summary={`Ver detalle (${rules.length})`} open={open} onOpenChange={setOpen}>
      <ul className="mt-1 min-w-0">
        {rules.map((rule, index) => (
          <li
            key={`${rule.code}-${index}`}
            className="min-w-0 border-t border-border-subtle py-1.5 first:border-t-0"
          >
            <p className="text-meta text-text-primary">{rule.explanation}</p>
            <p className="mt-0.5 font-mono text-meta wrap-anywhere text-text-muted">
              {rule.code}
            </p>
          </li>
        ))}
      </ul>
    </Disclosure>
  );
}

function GroupedReasonDetails({ reasons }: { reasons: readonly string[] }) {
  const [open, setOpen] = useState(false);
  return (
    <Disclosure summary={`Ver detalle (${reasons.length})`} open={open} onOpenChange={setOpen}>
      <ul className="mt-1 min-w-0">
        {reasons.map((reason, index) => (
          <li
            key={`${reason}-${index}`}
            className="min-w-0 border-t border-border-subtle py-1 text-meta wrap-anywhere text-text-secondary first:border-t-0"
          >
            {reason}
          </li>
        ))}
      </ul>
    </Disclosure>
  );
}

/**
 * Task detail `Evidencias` subtab: renders `VerificationEvidence` receipt,
 * lazy image grid with fullscreen viewer, and inline `Range 206` video list.
 */
export function EvidenceTab() {
  const { detail } = useTaskDetailContext();
  const taskId = detail.task.task_id;
  const verification = detail.verification_evidence;
  const stale = detail.evidence_stale === true || verification?.evidence_stale === true;
  // Before the first verification there is nothing that could be out of date.
  const outdated = stale && verification?.check_outcome !== "pending";
  const validEvidence = detail.evidence_stale === false && verification?.evidence_stale !== true;
  const historicalNoDigest = Boolean(verification) && !verification?.candidate_digest;
  const unknownValidity = !stale && detail.evidence_stale !== false;
  const approvalSummary = detail.approval_summary ?? null;
  const tamperingAudit =
    validEvidence && !historicalNoDigest ? (approvalSummary?.tampering_audit ?? null) : null;
  const tamperingApproved = tamperingAudit?.status === "approved";
  const riskRules = approvalSummary?.risk_rules ?? [];
  const groupedRisk = groupRiskRules(riskRules);
  const groupedTampering = groupedRisk.tampering.length >= 2 ? groupedRisk.tampering : [];
  const plainRiskRules = groupedTampering.length > 0 ? groupedRisk.regular : riskRules;
  const missing = verification?.missing_captures ?? [];
  const checksCount = verification?.checks.length ?? 0;
  const checkTone =
    stale || historicalNoDigest || unknownValidity || checksCount === 0
      ? "idle"
      : verification?.all_checks_passed
        ? "pass"
        : "fail";

  return (
    <div className="min-w-0 flex-1">
      {outdated && (
        <div role="alert" className="flex items-start gap-3 border-b border-border-subtle px-4 py-3 lg:px-6">
          <SignalGlyph tone="attention" className="mt-1 shrink-0" />
          <div>
            <p className="text-body font-medium lg:text-dense">Evidencia desactualizada</p>
            <p className="text-meta text-text-secondary">
              Se han ocultado las capturas y los vídeos hasta que se pueda verificar la versión actual.
            </p>
          </div>
        </div>
      )}
      {validEvidence && !historicalNoDigest && missing.length > 0 && (
        <div role="status" className="flex items-start gap-3 border-b border-border-subtle px-4 py-3 lg:px-6">
          <SignalGlyph tone="attention" className="mt-1 shrink-0" />
          <p className="min-w-0 text-meta wrap-anywhere text-text-secondary">
            {missing.length === 1 ? "Falta la captura" : "Faltan las capturas"}{" "}
            <span className="font-mono wrap-anywhere">{missing.join(", ")}</span>
          </p>
        </div>
      )}
      {validEvidence && verification && (
        <ReceiptMedia
          key={mediaVersion(taskId, verification)}
          taskId={taskId}
          receipt={verification}
        />
      )}
      {verification && (
        <Section
          id="evidence-receipt"
          title={outdated ? "Verificación anterior" : "Recibo de verificación"}
          count={checksCount}
          tone={checkTone}
          action={
            <SignalLabel tone={checkTone}>
              {outdated
                ? "Histórico"
                : verification.check_outcome === "pending"
                  ? "Pendiente de verificar"
                  : historicalNoDigest
                    ? "Histórico sin huella"
                    : unknownValidity
                      ? "Vigencia no confirmada"
                      : checksCount === 0
                        ? "Sin pruebas técnicas"
                        : verification.all_checks_passed
                          ? "Superadas"
                          : "Fallidas"}
            </SignalLabel>
          }
        >
          <Row
            leading={<SignalGlyph tone={checkTone} />}
            title={`Etapa ${verification.stage_id}`}
            meta={
              <span className="num flex flex-wrap gap-x-3 font-mono">
                {verification.attempt != null && <span>Intento {verification.attempt}</span>}
                {verification.candidate_digest && (
                  <span title={verification.candidate_digest}>Fuentes {verification.candidate_digest.slice(0, 12)}</span>
                )}
              </span>
            }
          />

          {verification.tampering.flagged && (
            <div
              role="alert"
              className="flex min-w-0 items-start gap-3 border-b border-border-subtle px-4 py-3 lg:px-6"
            >
              <SignalGlyph tone={tamperingApproved ? "attention" : "fail"} className="mt-1 shrink-0" />
              <div className="min-w-0 flex-1">
                <p
                  className={
                    tamperingApproved
                      ? "text-body font-medium text-text-primary lg:text-dense"
                      : "text-body font-medium text-signal-fail lg:text-dense"
                  }
                >
                  Posible manipulación de tests detectada
                </p>
                {verification.tampering.reasons.length > 0 &&
                  (tamperingApproved && verification.tampering.reasons.length > 2 ? (
                    <div className="mt-1">
                      <GroupedReasonDetails
                        key={`${taskId}-tampering-reasons`}
                        reasons={verification.tampering.reasons}
                      />
                    </div>
                  ) : (
                    <p className="mt-0.5 text-meta wrap-anywhere text-text-secondary">
                      {verification.tampering.reasons.join(" · ")}
                    </p>
                  ))}
                {tamperingAudit?.status === "approved" && (
                  <div className="mt-2 flex items-start gap-2 border-t border-border-subtle pt-2">
                    <SignalGlyph tone="pass" className="mt-0.5 shrink-0" />
                    <div className="min-w-0">
                      <p className="text-meta font-medium text-signal-pass">
                        {tamperingAudit.label}
                      </p>
                      <p className="text-meta text-text-secondary">{tamperingAudit.detail}</p>
                    </div>
                  </div>
                )}
                {tamperingAudit &&
                  (tamperingAudit.status === "changes_requested" ||
                    tamperingAudit.status === "escalated") && (
                    <div className="mt-2 flex items-start gap-2 border-t border-border-subtle pt-2">
                      <SignalGlyph
                        tone={tamperingAudit.status === "escalated" ? "attention" : "fail"}
                        className="mt-0.5 shrink-0"
                      />
                      <div className="min-w-0">
                        <p className="text-meta font-medium text-text-primary">
                          {tamperingAudit.label}
                        </p>
                        <p className="text-meta text-text-secondary">{tamperingAudit.detail}</p>
                      </div>
                    </div>
                  )}
              </div>
            </div>
          )}

          <RowList label="Comprobaciones de verificación">
            {verification.checks.map((check, index) => (
              <li key={`${check.command}-${index}`} className="min-w-0 border-b border-border-subtle">
                <Row
                  className="border-b-0"
                  leading={<SignalGlyph tone={check.passed ? "pass" : "fail"} />}
                  title={<span className="font-mono">{check.command}</span>}
                  meta={
                    <>
                      <span className="font-mono">{check.passed ? "Superada" : "Fallida"}</span>
                      <MetaSep />
                      <span className="num font-mono">exit {check.exit_code}</span>
                    </>
                  }
                  trailing={
                    <span className="num font-mono">{check.duration_sec.toFixed(1)}s</span>
                  }
                />
                {check.error_excerpt && (
                  <pre className="mx-4 mb-3 overflow-x-auto rounded-control border border-border-strong bg-surface-subtle px-3 py-2 font-mono text-mono text-signal-fail lg:mx-6">
                    {check.error_excerpt}
                  </pre>
                )}
              </li>
            ))}
          </RowList>
        </Section>
      )}

      <CriterionEvidence
        evidence={detail.criterion_evidence}
        hasReceipt={Boolean(verification)}
        validEvidence={Boolean(validEvidence && verification?.candidate_digest &&
          detail.criterion_evidence?.candidate_digest === verification.candidate_digest &&
          detail.criterion_evidence?.attempt === verification.attempt)}
      />

      {verification?.acceptance && <AcceptanceReceipt acceptance={verification.acceptance} />}

      {verification?.base_red && <BaseRedReceipt baseRed={verification.base_red} />}

      {verification?.risk_level && (
        <Section
          id="evidence-delivery-risk"
          title="Riesgo de entrega"
          tone={verification.risk_level === "high_risk" ? "attention" : "pass"}
        >
          <div className="flex min-w-0 items-start gap-3 border-b border-border-subtle px-4 py-3 lg:px-6">
            <SignalGlyph
              tone={verification.risk_level === "high_risk" ? "attention" : "pass"}
              className="mt-1 shrink-0"
            />
            <div className="min-w-0 flex-1">
              <p className="text-body font-medium text-text-primary lg:text-dense">
                {verification.risk_level === "low_risk"
                  ? "Riesgo bajo"
                  : verification.risk_level === "high_risk"
                    ? "Riesgo alto · requiere revisión humana"
                    : verification.risk_level}
              </p>
              {verification.risk_level === "high_risk" && (
                <p className="mt-0.5 text-meta text-text-secondary">
                  Puerta de revisión humana por política de riesgo; no indica un fallo técnico de las
                  pruebas.
                </p>
              )}
            </div>
          </div>
          {approvalSummary && approvalSummary.risk_rules.length > 0 && (
            <RowList label="Reglas de riesgo activadas">
              {plainRiskRules.map((rule, index) => (
                <li
                  key={`${rule.code}-${index}`}
                  className="min-w-0 border-b border-border-subtle px-4 py-2.5 lg:px-6"
                >
                  <p className="text-dense text-text-primary">{rule.explanation}</p>
                  <p className="mt-0.5 font-mono text-meta wrap-anywhere text-text-muted">
                    {rule.code}
                  </p>
                </li>
              ))}
              {groupedTampering.length > 0 && (
                <li className="min-w-0 border-b border-border-subtle px-4 py-2.5 lg:px-6">
                  <p className="text-dense text-text-primary">
                    Cambios en pruebas detectados en {groupedTampering.length} casos
                  </p>
                  <div className="mt-1">
                    <GroupedRuleDetails
                      key={`${taskId}-risk-rules`}
                      rules={groupedTampering}
                    />
                  </div>
                </li>
              )}
            </RowList>
          )}
        </Section>
      )}

      {verification?.exception_summary && (
        <Section id="evidence-exception" title="Incidencia de la tarea">
          <p className="border-b border-border-subtle px-4 py-3 text-meta wrap-anywhere text-text-secondary lg:px-6">
            {verification.exception_summary}
          </p>
        </Section>
      )}

      {!stale && unknownValidity && verification && (
        <div role="status" className="flex items-start gap-3 border-b border-border-subtle px-4 py-3 lg:px-6">
          <SignalGlyph tone="idle" className="mt-1 shrink-0" />
          <div>
            <p className="text-body font-medium lg:text-dense">Vigencia de evidencia no confirmada</p>
            <p className="text-meta text-text-secondary">
              Las capturas, los vídeos y los dictámenes favorables se omiten hasta confirmar la vigencia.
            </p>
          </div>
        </div>
      )}
      {!stale && !verification && (
        <EmptyState
          title="Esta tarea aún no tiene evidencias visuales"
          description="Los recibos de verificación, capturas y vídeos aparecerán aquí."
        />
      )}
    </div>
  );
}

// Remount the viewer and players together when a live update replaces the receipt.
function mediaVersion(taskId: string, receipt: VerificationEvidence) {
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

function ReceiptMedia({ taskId, receipt }: { taskId: string; receipt: VerificationEvidence }) {
  const [viewerArtifact, setViewerArtifact] = useState<ArtifactItem | null>(null);
  const items = receipt.all_checks_passed
    ? receipt.artifacts
    : receipt.artifacts.map((item) => ({ ...item, diagnostic: true }));
  const images = items.filter(isImageArtifact);
  const videos = items.filter(isVideoArtifact);

  return (
    <>
      {images.length > 0 && (
        <Section id="evidence-images" title="Capturas" count={images.length}>
          <div className="grid grid-cols-1 gap-3 border-b border-border-subtle px-4 py-4 sm:grid-cols-2 lg:grid-cols-3 lg:px-6">
            {images.map((art) => (
              <figure key={art.path} className="min-w-0">
                <MediaPreview>
                  {(onError) => (
                    <button
                      type="button"
                      aria-label={`Ampliar ${art.path}`}
                      onClick={() => setViewerArtifact(art)}
                      className="block min-h-11 w-full overflow-hidden rounded-control border border-border-strong transition-colors duration-150 ease-kb hover:bg-surface-subtle active:opacity-70"
                    >
                      <img
                        src={artifactUrl(taskId, art.path, art.sha256)}
                        loading="lazy"
                        alt={art.path}
                        onError={onError}
                        className="max-h-screen w-full object-contain"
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
        </Section>
      )}

      {videos.length > 0 && (
        <Section id="evidence-videos" title="Vídeos" count={videos.length}>
          <div className="flex min-w-0 flex-col gap-4 border-b border-border-subtle px-4 py-4 lg:px-6">
            {videos.map((art) => (
              <VideoItem key={art.path} taskId={taskId} artifact={art} />
            ))}
          </div>
        </Section>
      )}

      <ImageViewer
        taskId={taskId}
        artifact={viewerArtifact}
        onClose={() => setViewerArtifact(null)}
      />
    </>
  );
}
