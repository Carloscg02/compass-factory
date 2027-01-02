import { useId, useState } from "react";
import { ChevronRight } from "lucide-react";
import type {
  CriterionEvidence as CriterionEvidenceData,
  CriterionEvidenceItem,
} from "@/api/types";
import type { SignalTone } from "@/domain/status";
import { Prose } from "@/features/chat/Prose";
import { cn } from "@/ui/cn";
import { MetaSep, RowList, Section } from "@/ui/Layout";
import { SignalGlyph, toneTextClass } from "@/ui/Status";

type StateView = { label: string; tone: SignalTone };

const STATE_VIEWS: Record<string, StateView> = {
  pass: { label: "Superado", tone: "pass" },
  captured: { label: "Captura acreditada · revisión visual pendiente", tone: "attention" },
  fail: { label: "Fallo", tone: "fail" },
  error: { label: "Error", tone: "fail" },
  skipped: { label: "Omitido", tone: "idle" },
  absent: { label: "Ausente", tone: "attention" },
  expired: { label: "Caducado", tone: "attention" },
  duplicate: { label: "Duplicado", tone: "attention" },
  incoherent: { label: "Incoherente", tone: "fail" },
  pending: { label: "Pendiente", tone: "idle" },
};

const UNKNOWN_STATE: StateView = { label: "Desconocido", tone: "idle" };

const PROJECT_LABELS: Record<string, string> = {
  PASS: "Superado",
  FAIL: "Fallo",
  OMITIDO: "Omitido",
  ERROR: "Error",
  AUSENTE: "Ausente",
  CADUCADO: "Caducado",
  DUPLICADO: "Duplicado",
  INCOHERENTE: "Incoherente",
  PENDIENTE: "Pendiente",
};

function stateView(state: string, validEvidence: boolean): StateView {
  const view = Object.hasOwn(STATE_VIEWS, state) ? STATE_VIEWS[state] : UNKNOWN_STATE;
  if ((state === "pass" || state === "captured") && !validEvidence) {
    return { label: "Sin vigencia confirmada", tone: "idle" };
  }
  return view;
}

function projectLabel(label: string): string {
  const key = label.trim().toUpperCase();
  return Object.hasOwn(PROJECT_LABELS, key) ? PROJECT_LABELS[key] : label;
}

function CriterionRow({
  item,
  attempt,
  candidateDigest,
  validEvidence,
}: {
  item: CriterionEvidenceItem;
  attempt: number | null;
  candidateDigest: string | null;
  validEvidence: boolean;
}) {
  const [open, setOpen] = useState(false);
  const detailId = useId();
  const view = stateView(item.state, validEvidence);
  const labelClass = view.tone === "idle" ? "text-text-muted" : toneTextClass(view.tone);

  return (
    <li className="min-w-0 border-b border-border-subtle">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={detailId}
        onClick={() => setOpen((value) => !value)}
        className="flex min-h-14 w-full min-w-0 items-start gap-3 px-4 py-3 text-left transition-colors duration-150 ease-kb hover:bg-surface-subtle active:opacity-70 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent-primary lg:min-h-12 lg:px-6"
      >
        <SignalGlyph tone={view.tone} className="mt-1 shrink-0" />
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="text-body font-medium wrap-anywhere text-text-primary lg:text-dense">
            {item.criterion}
          </span>
          <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-text-secondary">
            <span className={cn("min-w-0 font-mono uppercase tracking-wide wrap-anywhere", labelClass)}>
              {view.label}
            </span>
            <MetaSep />
            <span className="font-mono wrap-anywhere text-text-muted">{item.criterion_id}</span>
            {item.essential && (
              <>
                <MetaSep />
                <span>Esencial</span>
              </>
            )}
          </span>
        </span>
        <ChevronRight
          aria-hidden="true"
          strokeWidth={1.5}
          className={cn(
            "mt-1 size-4 shrink-0 text-text-muted transition-transform duration-200 ease-kb",
            open && "rotate-90",
          )}
        />
      </button>
      <div
        id={detailId}
        hidden={!open}
        className="min-w-0 border-t border-border-subtle px-4 pb-3 pt-2 lg:px-6"
      >
        {open && (
          <dl className="space-y-2 text-meta">
            {item.detail && (
              <div>
                <dt className="text-text-muted">Detalle</dt>
                <dd className="wrap-anywhere text-text-secondary">{item.detail}</dd>
              </div>
            )}
            {item.test && (
              <div>
                <dt className="text-text-muted">Prueba</dt>
                <dd className="font-mono wrap-anywhere text-text-secondary">{item.test}</dd>
              </div>
            )}
            {item.scenario_id && (
              <div>
                <dt className="text-text-muted">Escenario</dt>
                <dd className="font-mono wrap-anywhere text-text-secondary">{item.scenario_id}</dd>
              </div>
            )}
            {attempt != null && (
              <div>
                <dt className="text-text-muted">Intento</dt>
                <dd className="num font-mono text-text-secondary">{attempt}</dd>
              </div>
            )}
            {candidateDigest && (
              <div>
                <dt className="text-text-muted">Revisión comprobada</dt>
                <dd className="font-mono wrap-anywhere text-text-secondary">{candidateDigest}</dd>
              </div>
            )}
            {validEvidence && item.projects.length > 0 && (
              <div>
                <dt className="text-text-muted">Plataforma</dt>
                <dd className="wrap-anywhere text-text-secondary">
                  {item.projects.map(([project, label], index) => (
                    <span key={`${project}-${index}`}>
                      {index > 0 && " · "}
                      <span>
                        {project}: {projectLabel(label)}
                      </span>
                    </span>
                  ))}
                </dd>
              </div>
            )}
            {item.pending_coverage && (
              <div>
                <dt className="text-text-muted">Cobertura pendiente</dt>
                <dd className="wrap-anywhere text-text-secondary">{item.pending_coverage}</dd>
              </div>
            )}
            <div>
              <dt className="text-text-muted">Vehículo</dt>
              <dd className="font-mono wrap-anywhere text-text-secondary">
                {item.vehicle_raw || "Sin especificar"}
              </dd>
            </div>
            <div>
              <dt className="text-text-muted">Esencial</dt>
              <dd className="text-text-secondary">{item.essential ? "Sí" : "No"}</dd>
            </div>
          </dl>
        )}
      </div>
    </li>
  );
}

export function CriterionEvidence({
  evidence,
  hasReceipt,
  validEvidence,
}: {
  evidence: CriterionEvidenceData | null | undefined;
  hasReceipt: boolean;
  validEvidence: boolean;
}) {
  if (!evidence) {
    if (!hasReceipt) return null;
    return (
      <Section id="evidence-criteria" title="Resultados por criterio">
        <p className="border-b border-border-subtle px-4 py-3 text-meta wrap-anywhere text-text-secondary lg:px-6">
          Sin datos históricos por criterio en este recibo.
        </p>
      </Section>
    );
  }

  const notes = evidence.pending_coverage ?? [];
  const issues = evidence.validation_issues ?? [];
  const items = evidence.items ?? [];

  return (
    <Section id="evidence-criteria" title="Resultados por criterio" count={items.length}>
      {issues.length > 0 && (
        <div className="border-b border-border-subtle px-4 py-3 lg:px-6">
          <div className="flex min-w-0 items-start gap-3">
            <SignalGlyph tone="attention" className="mt-1 shrink-0" />
            <div className="min-w-0 flex-1">
              <p className="text-body font-medium text-text-primary lg:text-dense">
                Problemas de validación
              </p>
              <p className="text-meta wrap-anywhere text-text-secondary">
                {evidence.rejected_ids?.length ? "Criterios rechazados · " + evidence.rejected_ids.join(", ") : "Hay avisos de validación y no todos implican un rechazo."}
              </p>
              <ul
                aria-label="Problemas de validación"
                className="mt-1 list-disc pl-4 text-meta wrap-anywhere text-text-secondary"
              >
                {issues.map((issue, index) => (
                  <li key={`${issue}-${index}`}>{issue}</li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      )}
      {notes.length > 0 && (
        <div className="border-b border-border-subtle px-4 py-3 lg:px-6">
          <p className="text-meta font-medium text-text-muted">Notas pendientes</p>
          <ul
            aria-label="Notas pendientes de cobertura"
            className="mt-1 space-y-2"
          >
            {notes.map((note, index) => (
              <li key={`${note}-${index}`} className="min-w-0 wrap-anywhere">
                <Prose text={note} dense />
              </li>
            ))}
          </ul>
        </div>
      )}
      {items.length === 0 ? (
        <p className="border-b border-border-subtle px-4 py-3 text-meta text-text-secondary lg:px-6">
          Sin criterios en el contrato.
        </p>
      ) : (
        <>
          <p className="border-b border-border-subtle px-4 py-2 text-meta text-text-secondary lg:px-6">
            Un resultado superado no demuestra por sí solo que la prueba sea pertinente.
          </p>
          <RowList label="Criterios de la orden">
            {items.map((item, index) => (
              <CriterionRow
                key={`${item.criterion_id}-${index}`}
                item={item}
                attempt={evidence.attempt}
                candidateDigest={item.checked_digest}
                validEvidence={validEvidence}
              />
            ))}
          </RowList>
        </>
      )}
    </Section>
  );
}
