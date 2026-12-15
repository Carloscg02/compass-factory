import { useState } from "react";
import type { BaseRedEvidence, BaseRedStatus } from "@/api/types";
import type { SignalTone } from "@/domain/status";
import { Disclosure } from "@/ui/Disclosure";
import { RowList, Section } from "@/ui/Layout";
import { SignalLabel } from "@/ui/Status";

const OUTCOME = {
  fail_then_pass: { tone: "pass", label: "Falla en base · pasa en candidato" },
  pass_then_pass: { tone: "idle", label: "Pasa en base y candidato" },
  inconclusive: { tone: "attention", label: "No concluyente" },
  skipped: { tone: "idle", label: "Omitida" },
} satisfies Record<BaseRedStatus, { tone: SignalTone; label: string }>;

const duration = new Intl.NumberFormat("es", {
  style: "unit",
  unit: "second",
  maximumFractionDigits: 2,
});

export function BaseRedReceipt({ baseRed }: { baseRed: BaseRedEvidence }) {
  const [detailsOpen, setDetailsOpen] = useState(false);
  const outcome = OUTCOME[baseRed.status];

  return (
    <Section
      id="evidence-base-red"
      title="Base-Red"
      count={baseRed.test_files.length}
      tone={outcome.tone}
      action={<SignalLabel tone={outcome.tone}>{outcome.label}</SignalLabel>}
    >
      <div className="space-y-1 border-b border-border-subtle px-4 py-3 lg:px-6">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <p className="text-body font-medium text-text-primary lg:text-dense">
            Modo observación ({baseRed.mode || "shadow"})
          </p>
          <span className="num ml-auto whitespace-nowrap font-mono text-meta text-text-muted">
            {duration.format(baseRed.duration_sec)}
          </span>
        </div>
        <p className="text-meta text-text-secondary">
          Se ejecuta sobre un checkout aislado de base_ref sin afectar las comprobaciones ordinarias.
        </p>
        {baseRed.reason && (
          <p className="text-meta wrap-anywhere text-text-primary">{baseRed.reason}</p>
        )}
      </div>

      {baseRed.test_files.length > 0 && (
        <RowList label="Pruebas evaluadas en Base-Red">
          {baseRed.test_files.map((filePath) => (
            <li
              key={filePath}
              className="min-w-0 border-b border-border-subtle px-4 py-2.5 font-mono text-meta wrap-anywhere text-text-secondary lg:px-6"
            >
              {filePath}
            </li>
          ))}
        </RowList>
      )}

      {baseRed.error_excerpt && (
        <div className="border-b border-border-subtle px-4 py-3 lg:px-6">
          <pre className="overflow-x-auto rounded-control border border-border-strong bg-surface-subtle px-3 py-2 font-mono text-mono text-text-secondary">
            {baseRed.error_excerpt}
          </pre>
        </div>
      )}

      <Disclosure
        summary="Detalles técnicos Base-Red"
        open={detailsOpen}
        onOpenChange={setDetailsOpen}
        className="border-b border-border-subtle px-4 lg:px-6"
      >
        <dl className="space-y-2 pb-3 text-meta">
          <div>
            <dt className="text-text-muted">Referencia base</dt>
            <dd className="font-mono wrap-anywhere text-text-secondary">
              {baseRed.base_ref || "HEAD"}
            </dd>
          </div>
          {baseRed.command && (
            <div>
              <dt className="text-text-muted">Comando ejecutado</dt>
              <dd className="font-mono wrap-anywhere text-text-secondary">{baseRed.command}</dd>
            </div>
          )}
          <div>
            <dt className="text-text-muted">Código de salida en base</dt>
            <dd className="num font-mono text-text-secondary">
              {baseRed.base_exit_code == null ? "Sin ejecutar" : `exit ${baseRed.base_exit_code}`}
            </dd>
          </div>
        </dl>
      </Disclosure>
    </Section>
  );
}
