import { ApiError } from "@/api/client";
import { SelectField } from "@/ui/Field";
import type { useChatChoices } from "./api";
import type { ChatChoice } from "./types";

const LABELS = { model: "Modelo", effort: "Razonamiento" };

type Chosen = Record<string, string>;

/** Of what was chosen, what the agent still offers. Nothing while that is not known. */
export function stillOffered(chosen: Chosen, offered: ChatChoice[] | undefined): Chosen {
  const valid = ([id, value]: [string, string]) =>
    offered?.some((choice) => choice.id === id && choice.options.some((option) => option.value === value));
  return Object.fromEntries(Object.entries(chosen).filter(valid));
}

/** `chosen` with another value for `id`. An empty one leaves it to the agent. */
export function withChoice(chosen: Chosen, id: string, value: string): Chosen {
  const rest = Object.fromEntries(Object.entries(chosen).filter(([name]) => name !== id));
  return value ? { ...rest, [id]: value } : rest;
}

/** The model and how much it thinks, among what the agent announces. */
export function Choices({
  query,
  chosen,
  saved = {},
  onChoose,
  disabled,
}: {
  query: ReturnType<typeof useChatChoices>;
  chosen: Chosen;
  /** What the thread already has: that cannot be left to the agent again, only changed. */
  saved?: Chosen;
  onChoose: (id: string, value: string) => void;
  disabled?: boolean;
}) {
  // An older service does not have this, and that is not worth telling.
  const failed = query.error && !(query.error instanceof ApiError && query.error.status === 404);
  return (
    <>
      {!failed &&
        (query.data ?? query.models).map(({ id, kind, value, options }) => {
          const named = options.find((option) => option.value === value)?.name;
          const own = options.some((option) => option.value === "default");
          const current = chosen[id] ?? (own ? "default" : "");
          // One that is no longer offered is shown, so that it is seen why another has to be chosen.
          const gone = current !== "" && !options.some((option) => option.value === current);
          return (
            <SelectField
              key={id}
              label={LABELS[kind]}
              value={current}
              onChange={(event) => onChoose(id, event.target.value)}
              options={[
                ...(own || saved[id] ? [] : [{ value: "", label: named ? `Predeterminado (${named})` : "Predeterminado" }]),
                ...(gone ? [{ value: current, label: `${current} · no disponible` }] : []),
                ...options.map((option) => ({ value: option.value, label: option.name })),
              ]}
              disabled={disabled}
            />
          );
        })}
      {(failed || query.refused || query.isLoading) && (
        <p role="status" className="text-dense text-text-secondary lg:text-meta">
          {failed
            ? "Ahora no se puede elegir modelo: el agente no dice cuáles tiene."
            : query.refused
              ? "El agente no acepta ahora ese modelo. Elige otro."
              : "Cargando los modelos…"}
        </p>
      )}
    </>
  );
}
