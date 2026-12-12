import { useState } from "react";
import type { AcceptanceEvidence, AcceptanceStatus } from "@/api/types";
import type { SignalTone } from "@/domain/status";
import { Disclosure } from "@/ui/Disclosure";
import { RowList, Section } from "@/ui/Layout";
import { SignalLabel } from "@/ui/Status";

const OUTCOME = {
  pass: { tone: "pass", label: "Cumple" },
  fail: { tone: "fail", label: "Incumple" },
  error: { tone: "attention", label: "Error de ejecución" },
} satisfies Record<AcceptanceStatus, { tone: SignalTone; label: string }>;

const MODE = {
  shadow: {
    label: "Modo observación",
    description: "Los resultados se registran sin afectar la decisión de entrega.",
  },
  enforce: {
    label: "Modo obligatorio",
    description: "La entrega exige superar estos escenarios y se decide tras la evaluación de riesgo.",
  },
};

const REASON_ES = new Map([
  ["Scenario command is not executable.", "El comando del escenario no se puede ejecutar."],
  ["Checker could not execute the scenario.", "El verificador no pudo ejecutar el escenario."],
  ["Checker did not return exactly one scenario result.", "Se esperaba un único resultado del verificador para este escenario."],
  ["Checker returned an invalid duration.", "El verificador devolvió una duración no válida."],
  ["Checker returned a result for a different command.", "El verificador devolvió el resultado de otro comando."],
  ["Scenario did not complete normally.", "El escenario terminó de forma anómala."],
  ["Checker reported an unsuccessful execution.", "El verificador informó de un fallo de ejecución."],
  ["Scenario exited with a nonzero status.", "El escenario terminó con un código de salida distinto de cero."],
  ["Checker returned invalid stdout.", "El verificador devolvió una salida estándar no válida."],
  ["Observed stdout did not match the expected output.", "La salida observada difiere de la esperada."],
  ["Observed stdout matched the expected output.", "La salida observada coincide con la esperada."],
  ["Candidate changed while evaluating.", "El candidato cambió durante la evaluación."],
]);

const duration = new Intl.NumberFormat("es", {
  style: "unit",
  unit: "second",
  maximumFractionDigits: 2,
});

export function AcceptanceReceipt({ acceptance }: { acceptance: AcceptanceEvidence }) {
  const [traceOpen, setTraceOpen] = useState(false);
  const outcome = OUTCOME[acceptance.status];
  const mode = MODE[acceptance.mode];

  return (
    <Section
      id="evidence-acceptance"
      title="Aceptación funcional"
      action={<SignalLabel tone={outcome.tone}>{outcome.label}</SignalLabel>}
    >
      <div className="space-y-1 border-b border-border-subtle px-4 py-3 lg:px-6">
        <p className="text-body font-medium text-text-primary lg:text-dense">{mode.label}</p>
        <p className="text-meta text-text-secondary">{mode.description}</p>
      </div>

      {acceptance.results.length === 0 ? (
        <p className="border-b border-border-subtle px-4 py-3 text-meta text-text-secondary lg:px-6">
          Este recibo no contiene resultados por escenario.
        </p>
      ) : (
        <RowList label="Escenarios de aceptación">
          {acceptance.results.map((result) => {
            const resultOutcome = OUTCOME[result.status];
            return (
              <li key={result.id} className="min-w-0 space-y-1 border-b border-border-subtle px-4 py-3 lg:px-6">
                <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                  <SignalLabel tone={resultOutcome.tone}>{resultOutcome.label}</SignalLabel>
                  <span className="num ml-auto whitespace-nowrap font-mono text-meta text-text-muted">
                    {duration.format(result.duration_sec)}
                  </span>
                </div>
                <p className="font-mono text-meta wrap-anywhere text-text-muted">{result.id}</p>
                <p className="text-body font-medium wrap-anywhere text-text-primary lg:text-dense">
                  {result.criterion}
                </p>
                {result.reason && (
                  <p className="text-meta wrap-anywhere text-text-secondary">
                    {REASON_ES.get(result.reason) ?? result.reason}
                  </p>
                )}
              </li>
            );
          })}
        </RowList>
      )}

      <Disclosure
        summary="Huellas de verificación"
        open={traceOpen}
        onOpenChange={setTraceOpen}
        className="border-b border-border-subtle px-4 lg:px-6"
      >
        <dl className="space-y-2 pb-3 text-meta">
          <div>
            <dt className="text-text-muted">Política de aceptación</dt>
            <dd className="font-mono wrap-anywhere text-text-secondary">{acceptance.fingerprint}</dd>
          </div>
          <div>
            <dt className="text-text-muted">Candidato verificado</dt>
            <dd className="font-mono wrap-anywhere text-text-secondary">
              {acceptance.candidate || "Sin huella disponible"}
            </dd>
          </div>
        </dl>
      </Disclosure>
    </Section>
  );
}
