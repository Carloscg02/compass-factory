import { Link } from "react-router";
import type { TaskDetailResponse } from "@/api/types";
import type { SignalTone } from "@/domain/status";
import { MetaSep, Section } from "@/ui/Layout";
import { SignalGlyph } from "@/ui/Status";
import { parsePrLink } from "./prLink";

interface AuditVerdict {
  tone: SignalTone;
  label: string;
  detail?: string;
}

interface EvidenceValidity {
  isStale: boolean;
  isHistorical: boolean;
  isValidEvidence: boolean;
  isUnknownValidity: boolean;
}

function checksOutcome(
  detail: TaskDetailResponse,
  validity: EvidenceValidity,
): { tone: SignalTone; text: string } {
  const summary = detail.approval_summary;
  const checks = summary?.checks;
  let baseText: string;
  let baseTone: SignalTone;
  if (checks) {
    baseTone = checks.total === 0 ? "idle" : checks.failed_count > 0 ? "fail" : "pass";
    baseText = checks.summary;
  } else {
    const evidence = detail.verification_evidence ?? detail.task.verification_evidence;
    const items = evidence?.checks ?? [];
    if (items.length === 0) {
      baseTone = "idle";
      baseText = "Sin comprobaciones registradas";
    } else {
      const passed = items.filter((item) => item.passed).length;
      const failed = items.length - passed;
      baseTone = failed > 0 ? "fail" : "pass";
      baseText =
        failed === 0
          ? `${passed}/${items.length} ${items.length === 1 ? "comprobación superada" : "comprobaciones superadas"}`
          : `${passed}/${items.length} superadas · ${failed} ${failed === 1 ? "fallida" : "fallidas"}`;
    }
  }
  if (!validity.isValidEvidence) {
    const suffix = validity.isStale
      ? " (histórico)"
      : validity.isUnknownValidity
        ? " (vigencia no confirmada)"
        : validity.isHistorical
          ? " (histórico sin huella)"
          : "";
    return { tone: "idle", text: `${baseText}${suffix}` };
  }
  return { tone: baseTone, text: baseText };
}

function auditOutcome(
  detail: TaskDetailResponse,
  isValidEvidence: boolean,
): AuditVerdict | null {
  if (!isValidEvidence) return null;
  const audit = detail.approval_summary?.tampering_audit;
  if (audit) {
    const tone: SignalTone =
      audit.status === "approved"
        ? "pass"
        : audit.status === "changes_requested"
          ? "fail"
          : audit.status === "escalated"
            ? "attention"
            : "idle";
    return { tone, label: audit.label, detail: audit.detail };
  }
  const auditStep = [...detail.step_runs]
    .reverse()
    .find((step) => {
      const stage = step.stage_id.toLowerCase();
      return stage === "review" || stage === "code_audit";
    });
  if (!auditStep) return null;
  const verdict = /VERDICT:\s*([A-Z_]+)/i.exec(auditStep.summary ?? "")?.[1]?.toUpperCase();
  if (verdict === "APPROVED") {
    return { tone: "pass", label: "Aprobado por el Auditor" };
  }
  if (verdict === "REQUEST_CHANGES" || verdict === "REJECTED") {
    return { tone: "fail", label: "Cambios solicitados por el Auditor" };
  }
  if (verdict === "ESCALATE_SPEC") {
    return { tone: "attention", label: "Escalado a especificación" };
  }
  const fallback = auditStep.summary?.split("\n")[0]?.trim();
  return fallback ? { tone: "idle", label: fallback } : null;
}

/**
 * Compact executive delivery summary for COMPLETED tasks on the continuous canvas.
 */
export function DeliverySummary({ detail }: { detail: TaskDetailResponse }) {
  const task = detail.task;
  const evidence = detail.verification_evidence ?? task.verification_evidence;
  const summary = detail.approval_summary ?? null;
  const isStale = detail.evidence_stale === true || evidence?.evidence_stale === true;
  const isHistorical = Boolean(evidence) && !evidence?.candidate_digest;
  const isValidEvidence =
    detail.evidence_stale === false &&
    Boolean(evidence) &&
    evidence?.evidence_stale !== true &&
    !isHistorical;
  const isUnknownValidity = !isStale && detail.evidence_stale !== false;
  const checks = checksOutcome(detail, {
    isStale,
    isHistorical,
    isValidEvidence,
    isUnknownValidity,
  });
  const audit = auditOutcome(detail, isValidEvidence);
  const prLink = parsePrLink(
    task.pr_url ??
      detail.merge_governance?.pr_url ??
      evidence?.merge_governance?.pr_url,
  );

  return (
    <Section id="thread-delivery-summary" title="Resumen de entrega">
      <div className="border-b border-border-subtle px-4 py-2.5 lg:px-6">
        <p className="font-mono text-meta uppercase text-text-muted">Qué cambió</p>
        <p className="mt-1 text-dense wrap-anywhere text-text-primary">
          {summary?.change_summary || task.title}
        </p>
      </div>

      <div className="border-b border-border-subtle px-4 py-2.5 lg:px-6">
        <p className="font-mono text-meta uppercase text-text-muted">Comprobaciones</p>
        <div className="mt-1 flex min-w-0 items-center gap-2">
          <SignalGlyph tone={checks.tone} className="shrink-0" />
          <p className="num text-dense text-text-primary">{checks.text}</p>
        </div>
      </div>

      {audit && (
        <div className="border-b border-border-subtle px-4 py-2.5 lg:px-6">
          <p className="font-mono text-meta uppercase text-text-muted">Dictamen de auditoría</p>
          <div className="mt-1 flex min-w-0 items-start gap-2">
            <SignalGlyph tone={audit.tone} className="mt-0.5 shrink-0" />
            <div className="min-w-0">
              <p className="text-dense font-medium text-text-primary">{audit.label}</p>
              {audit.detail && (
                <p className="text-meta text-text-secondary">{audit.detail}</p>
              )}
            </div>
          </div>
        </div>
      )}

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

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border-subtle px-4 py-2.5 text-meta lg:px-6">
        <span className="font-mono uppercase text-text-muted">Accesos rápidos</span>
        <MetaSep />
        <Link
          to="../evidence"
          relative="path"
          className="rounded-control underline underline-offset-2 transition-colors duration-150 ease-kb hover:text-text-primary active:opacity-70"
        >
          Evidencias
        </Link>
        <MetaSep />
        <Link
          to="../diff"
          relative="path"
          className="rounded-control underline underline-offset-2 transition-colors duration-150 ease-kb hover:text-text-primary active:opacity-70"
        >
          Diff
        </Link>
      </div>
    </Section>
  );
}
