import { Link } from "react-router";
import type { TaskDetailResponse } from "@/api/types";
import type { SignalTone } from "@/domain/status";
import { MetaSep, Section } from "@/ui/Layout";
import { SignalGlyph } from "@/ui/Status";
import { parsePrLink } from "./prLink";
import { INTERNAL_STEP_RUNNERS } from "./threadSteps";

const BOUNDARY_STAGES: ReadonlySet<string> = new Set([
  "build",
  "implement",
  "fix",
  "verify",
  "check",
]);
const AUDIT_STAGES: ReadonlySet<string> = new Set(["review", "code_audit"]);
const AUDIT_ROLES: ReadonlySet<string> = new Set(["auditor", "reviewer"]);
const REQUEST_CHANGES_VERDICTS: ReadonlySet<string> = new Set([
  "REQUEST_CHANGES",
  "CHANGES_REQUESTED",
  "REJECTED",
]);

function normalizeStepField(value: string | null | undefined): string {
  return (value ?? "").trim().toLowerCase();
}

function fallbackAuditOutcome(detail: TaskDetailResponse): AuditVerdict | null {
  const evidence = detail.verification_evidence ?? detail.task.verification_evidence;
  const evidenceStage = normalizeStepField(evidence?.stage_id);

  let lastBoundaryIdx = -1;
  detail.step_runs.forEach((step, index) => {
    if (INTERNAL_STEP_RUNNERS.has(normalizeStepField(step.runner))) return;
    const stage = normalizeStepField(step.stage_id);
    if (
      BOUNDARY_STAGES.has(stage) ||
      (evidenceStage !== "" && stage === evidenceStage)
    ) {
      lastBoundaryIdx = index;
    }
  });

  const candidates = detail.step_runs
    .slice(lastBoundaryIdx + 1)
    .filter((step) => {
      const stage = normalizeStepField(step.stage_id);
      const role = normalizeStepField(step.role);
      const runner = normalizeStepField(step.runner);
      if (!AUDIT_STAGES.has(stage)) return false;
      if (!AUDIT_ROLES.has(role)) return false;
      if (runner === "rdd_gate" || INTERNAL_STEP_RUNNERS.has(runner)) return false;
      return true;
    });
  const auditStep = candidates[candidates.length - 1];
  if (!auditStep) return null;

  const status = auditStep.status.trim().toLowerCase();
  const hasTechError =
    auditStep.exit_code !== 0 || Boolean(auditStep.error?.trim());
  if (status.startsWith("skipped") || hasTechError) return null;

  const verdicts = new Set<string>();
  const verdictPattern =
    /^[ \t]*(?:>[ \t]*)?(?:\*\*|`)?[ \t]*(?:FINAL[ \t]+)?VERDICT[ \t]*:[ \t]*(REQUEST_CHANGES|CHANGES_REQUESTED|REJECTED|APPROVED|ESCALATE_SPEC)[ \t]*(?:\*\*|`)?\.?[ \t]*$/gim;
  for (const match of (auditStep.summary ?? "").matchAll(verdictPattern)) {
    verdicts.add(match[1].toUpperCase());
  }

  if (
    (status === "success" || status === "approved") &&
    verdicts.size === 1 &&
    verdicts.has("APPROVED")
  ) {
    return { tone: "pass", label: "Aprobado por el Auditor" };
  }
  const onlyVerdict = verdicts.size === 1 ? [...verdicts][0] : null;
  if (
    status === "request_changes" ||
    status === "changes_requested" ||
    status === "rejected" ||
    (status === "failure" &&
      onlyVerdict !== null &&
      REQUEST_CHANGES_VERDICTS.has(onlyVerdict))
  ) {
    return { tone: "fail", label: "Cambios solicitados por el Auditor" };
  }
  if (
    status === "escalate" ||
    status === "escalated" ||
    (verdicts.size === 1 && verdicts.has("ESCALATE_SPEC"))
  ) {
    return { tone: "attention", label: "Escalado a especificación" };
  }
  return null;
}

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
  return fallbackAuditOutcome(detail);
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
