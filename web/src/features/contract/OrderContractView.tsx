import { useState, type ReactNode } from "react";
import { ApiError } from "@/api/client";
import type { ContractCriterion, ContractTerms } from "@/api/types";
import { Button } from "@/ui/Button";
import { Disclosure } from "@/ui/Disclosure";
import { SelectField, TextArea, TextField, Toggle } from "@/ui/Field";
import { ErrorState, SkeletonRows, errorMessage } from "@/ui/States";
import { SignalLabel } from "@/ui/Status";
import type { OrderContractState } from "./useOrderContract";

const PROOFS = [
  { value: "new-seam-test", label: "Prueba automática nueva" },
  { value: "existing-test", label: "Prueba automática que ya existe" },
  { value: "visual-check", label: "Revisión visual" },
  { value: "manual-only", label: "Comprobación a mano" },
];

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <h3 className="text-meta font-medium text-text-muted">{title}</h3>
      <div className="flex min-w-0 flex-col gap-1 wrap-anywhere text-body text-text-primary lg:text-dense">
        {children}
      </div>
    </div>
  );
}

function Lines({ items }: { items: readonly string[] }) {
  return (
    <ul className="list-disc pl-4 text-meta text-text-secondary">
      {items.map((item) => (
        <li key={item} className="wrap-anywhere">
          {item}
        </li>
      ))}
    </ul>
  );
}

function parts(count: number): string {
  return count === 1 ? "1 parte del proyecto" : `${count} partes del proyecto`;
}

function CriterionFields({
  criterion,
  index,
  onChange,
  onRemove,
  disabled,
}: {
  criterion: ContractCriterion;
  index: number;
  onChange: (next: ContractCriterion) => void;
  onRemove: () => void;
  disabled?: boolean;
}) {
  const name = `criterio ${index + 1}`;
  const proofs = PROOFS.some((proof) => proof.value === criterion.prueba)
    ? PROOFS
    : [{ value: criterion.prueba, label: criterion.prueba || "Que la elija la fábrica" }, ...PROOFS];
  return (
    <fieldset disabled={disabled} className="flex min-w-0 flex-col gap-3 border-t border-border-subtle pt-3">
      <TextArea
        label={`Texto del ${name}`}
        rows={2}
        value={criterion.texto}
        onChange={(event) => onChange({ ...criterion, texto: event.target.value })}
      />
      <TextField
        label={`Identificador del ${name}`}
        value={criterion.id}
        onChange={(event) => onChange({ ...criterion, id: event.target.value })}
      />
      <SelectField
        label={`Cómo se comprueba el ${name}`}
        value={criterion.prueba}
        options={proofs}
        onChange={(event) => onChange({ ...criterion, prueba: event.target.value })}
      />
      <TextField
        label={`Archivo de prueba del ${name}`}
        value={criterion.objetivo}
        onChange={(event) => onChange({ ...criterion, objetivo: event.target.value })}
      />
      <Toggle
        label={`El ${name} es esencial`}
        checked={criterion.esencial}
        onChange={(esencial) => onChange({ ...criterion, esencial })}
      />
      <Button variant="ghost" size="sm" className="self-start" onClick={onRemove}>
        {`Quitar el ${name}`}
      </Button>
    </fieldset>
  );
}

function TermsFields({
  terms,
  onChange,
  disabled,
}: {
  terms: ContractTerms;
  onChange: (next: ContractTerms) => void;
  disabled?: boolean;
}) {
  const setCriteria = (criterios: ContractCriterion[]) => onChange({ ...terms, criterios });
  const setScope = (scope: Partial<ContractTerms["alcance"]>) =>
    onChange({ ...terms, alcance: { ...terms.alcance, ...scope } });
  return (
    <div className="flex min-w-0 flex-col gap-3 pb-2">
      <TextArea
        label="Resultado esperado"
        rows={2}
        value={terms.resultado}
        disabled={disabled}
        onChange={(event) => onChange({ ...terms, resultado: event.target.value })}
      />
      {terms.criterios.map((criterion, index) => (
        <CriterionFields
          key={index}
          criterion={criterion}
          index={index}
          disabled={disabled}
          onChange={(next) =>
            setCriteria(terms.criterios.map((old, i) => (i === index ? next : old)))
          }
          onRemove={() => setCriteria(terms.criterios.filter((_, i) => i !== index))}
        />
      ))}
      <Button
        size="sm"
        className="self-start"
        disabled={disabled}
        onClick={() => {
          const used = new Set(terms.criterios.map((criterion) => criterion.id));
          let next = terms.criterios.length + 1;
          while (used.has(`CA-${next}`)) next += 1;
          setCriteria([
            ...terms.criterios,
            { id: `CA-${next}`, texto: "", prueba: "new-seam-test", objetivo: "", esencial: true },
          ]);
        }}
      >
        Añadir criterio
      </Button>
      <TextArea
        label="Rutas que se pueden cambiar"
        hint="Una por línea."
        rows={3}
        spellCheck={false}
        value={terms.alcance.permitir.join("\n")}
        disabled={disabled}
        onChange={(event) => setScope({ permitir: event.target.value.split("\n") })}
      />
      <TextArea
        label="Rutas prohibidas"
        hint="Una por línea. Mandan sobre las permitidas."
        rows={2}
        spellCheck={false}
        value={terms.alcance.prohibir.join("\n")}
        disabled={disabled}
        onChange={(event) => setScope({ prohibir: event.target.value.split("\n") })}
      />
      <TextArea
        label="Dependencias"
        hint="Una por línea. La fábrica no comprueba si están terminadas."
        rows={2}
        value={terms.dependencias.join("\n")}
        disabled={disabled}
        onChange={(event) => onChange({ ...terms, dependencias: event.target.value.split("\n") })}
      />
    </div>
  );
}

const PROPOSED = "Lo propone la fábrica";

/** What a person agrees to when launching, in plain words. Paths and ids stay folded. */
export function OrderContractView({
  contract,
  disabled,
}: {
  contract: OrderContractState;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const { query, shown, terms, edit, unchecked, explicitAssistance, needsAssistance } = contract;
  if (query.isError) {
    return <ErrorState error={query.error} onRetry={contract.reload} />;
  }
  if (!shown || !terms) return <SkeletonRows count={3} label="Preparando el contrato" />;

  const essential = terms.criterios.filter((criterion) => criterion.esencial);
  const optional = terms.criterios.filter((criterion) => !criterion.esencial);
  const allowed = terms.alcance.permitir.filter((path) => path.trim()).length;
  const forbidden = terms.alcance.prohibir.filter((path) => path.trim()).length;
  const answer = (index: number, respuesta: string) =>
    edit({
      ...terms,
      decisiones: terms.decisiones.map((old, i) => (i === index ? { ...old, respuesta } : old)),
    });

  return (
    <section
      aria-label="Contrato del encargo"
      className="flex min-w-0 flex-col gap-4 border-b border-border-subtle pb-3"
    >
      {explicitAssistance && unchecked ? (
        <div className="flex flex-col gap-1">
          <SignalLabel tone="attention">Cambios por revisar</SignalLabel>
          <p className="text-meta text-text-secondary">
            Si queda algo pendiente, podrás elegir el modo asistido.
          </p>
        </div>
      ) : shown.errors.length > 0 ? (
        <div className="flex flex-col gap-1">
          <SignalLabel tone="attention">Hay que corregirlo</SignalLabel>
          <Lines items={shown.errors} />
        </div>
      ) : needsAssistance ? (
        <div className="flex flex-col gap-1">
          <SignalLabel tone="attention">Contrato incompleto</SignalLabel>
          <Lines items={shown.gaps} />
          <p className="text-meta text-text-secondary">
            En modo asistido la fábrica completa el encargo al planificar. La fusión requiere tu aprobación.
          </p>
        </div>
      ) : (
        <div className="flex flex-col gap-1">
          <SignalLabel tone="pass">Listo para lanzar</SignalLabel>
          {(unchecked || shown.gaps.length > 0) && (
            <p className="text-meta text-text-secondary">
              {unchecked
                ? "Tus cambios se revisan al lanzar. Si queda algo por completar, lo hace la fábrica y no se fusiona sin ti."
                : "La fábrica completa lo que falta al planificar. No se fusiona sin ti."}
            </p>
          )}
        </div>
      )}
      <Block title="Resultado">{terms.resultado || PROPOSED}</Block>
      <Block title="Cómo sabrás que está bien">
        {essential.length === 0 && <p>{PROPOSED}</p>}
        {essential.map((criterion, index) => (
          <p key={index}>{criterion.texto}</p>
        ))}
        {optional.map((criterion, index) => (
          <p key={index} className="text-text-secondary">
            {criterion.texto} (opcional)
          </p>
        ))}
      </Block>
      <Block title="Decisiones">
        {terms.decisiones.length === 0 && <p>Ninguna pendiente</p>}
        {terms.decisiones.map((decision, index) => (
          <TextField
            key={index}
            label={decision.pregunta}
            placeholder="Tu respuesta"
            hint={decision.respuesta ? undefined : "Si la dejas en blanco, te la preguntará antes de construir."}
            value={decision.respuesta}
            disabled={disabled}
            onChange={(event) => answer(index, event.target.value)}
          />
        ))}
      </Block>
      <Block title="Alcance">
        <p>
          {allowed === 0 ? PROPOSED : `Puede cambiar ${parts(allowed)}.`}
          {forbidden > 0 && ` Tiene prohibido tocar ${parts(forbidden)}.`}
        </p>
      </Block>
      <Block title="Presupuesto">
        <p className="num">
          {shown.max_calls > 0
            ? `Hasta ${shown.max_calls} llamadas a agentes`
            : "Sin tope de llamadas configurado"}
        </p>
      </Block>
      <Block title="Entrega">
        <p>{shown.delivery}</p>
        <p className="text-meta text-text-secondary">
          {shown.automatic_merge
            ? "Si el encargo está completo y el riesgo es bajo, la política del proyecto permite fusionar sin preguntarte. Factory y Harness siempre esperan tu aprobación."
            : "Lanzar autoriza a trabajar, no a fusionar."}
        </p>
      </Block>
      {shown.notes.length > 0 && (
        <Block title="Conviene que lo mires">
          <Lines items={shown.notes} />
        </Block>
      )}
      <Disclosure summary="Ver y editar los detalles" open={open} onOpenChange={setOpen}>
        <TermsFields terms={terms} onChange={edit} disabled={disabled} />
      </Disclosure>
    </section>
  );
}

/** Failure of a launch. A conflict offers the only useful way out: reading it again. */
export function LaunchError({ error, onReload }: { error: unknown; onReload: () => void }) {
  if (!error) return null;
  return (
    <div className="flex flex-col items-start gap-2">
      <p role="alert" className="text-meta text-signal-fail">
        {errorMessage(error)}
      </p>
      {error instanceof ApiError && error.status === 409 && (
        <Button size="sm" onClick={onReload}>
          Ver la versión actual
        </Button>
      )}
    </div>
  );
}

/** Always in view: the person can launch without looking for the button. */
export function LaunchActions({
  contract,
  submitting,
  onConfirm,
  onAssisted,
}: {
  contract: OrderContractState;
  submitting: "confirm" | "assisted" | null;
  /** Only this button launches. Pressing Enter in a field does not. */
  onConfirm: () => void;
  onAssisted: () => void;
}) {
  const busy = submitting !== null;
  const { shown, unchecked, explicitAssistance, needsAssistance } = contract;
  // An incomplete order never merges alone, so the second button would do the same.
  const mayMerge = shown?.automatic_merge &&
    (unchecked ? !explicitAssistance : shown.gaps.length === 0);
  return (
    <div className="sticky bottom-0 flex items-center justify-end gap-2 border-t border-border-subtle bg-surface-elevated px-4 py-3 lg:px-6">
      {mayMerge && (
        <Button onClick={onAssisted} disabled={!contract.canLaunch || busy} busy={submitting === "assisted"}>
          Lanzar sin fusión automática
        </Button>
      )}
      <Button
        variant="primary"
        onClick={needsAssistance ? onAssisted : onConfirm}
        disabled={!contract.canLaunch || busy}
        busy={submitting === (needsAssistance ? "assisted" : "confirm")}
      >
        {needsAssistance
          ? "Lanzar en modo asistido"
          : explicitAssistance && unchecked ? "Revisar y lanzar" : "Lanzar"}
      </Button>
    </div>
  );
}
