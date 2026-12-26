import type { UseQueryResult } from "@tanstack/react-query";
import { ApiError } from "@/api/client";
import { SelectField } from "@/ui/Field";
import type { ChatChoice } from "./types";

const LABELS = { model: "Modelo", effort: "Razonamiento" };

/** Of what was chosen, what the agent still offers. Undefined `offered`: it is not known yet. */
export function stillOffered(chosen: Record<string, string>, offered: ChatChoice[] | undefined) {
  if (!offered) return {};
  const valid = ([id, value]: [string, string]) =>
    offered.some((choice) => choice.id === id && choice.options.some((option) => option.value === value));
  return Object.fromEntries(Object.entries(chosen).filter(valid));
}

/** The model and how much it thinks, among what the agent announces. */
export function Choices({
  query,
  chosen,
  onChoose,
  disabled,
}: {
  query: UseQueryResult<ChatChoice[]>;
  chosen: Record<string, string>;
  onChoose: (id: string, value: string) => void;
  disabled?: boolean;
}) {
  // An older service does not have this, and that is not worth telling.
  const failed = query.isError && !(query.error instanceof ApiError && query.error.status === 404);
  if (query.isLoading || failed) {
    return (
      <p role="status" className="text-dense text-text-secondary lg:text-meta">
        {failed ? "No se han podido cargar los modelos. Contestará el de siempre." : "Cargando los modelos…"}
      </p>
    );
  }
  return query.data?.map(({ id, kind, value, options }) => {
    const current = chosen[id] ?? value ?? "";
    // One that is no longer offered is shown, so that it is seen why another has to be chosen.
    const gone = !options.some((option) => option.value === current);
    return (
      <SelectField
        key={id}
        label={LABELS[kind]}
        value={current}
        onChange={(event) => onChoose(id, event.target.value)}
        options={[
          ...(gone ? [{ value: current, label: current ? `${current} · no disponible` : "El del agente" }] : []),
          ...options.map((option) => ({ value: option.value, label: option.name })),
        ]}
        disabled={disabled}
      />
    );
  });
}
