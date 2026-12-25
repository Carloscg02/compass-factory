import type { ChatBudget } from "./types";

/** What is left for an agent that costs money. Each message uses one. */
export function BudgetNote({ budget }: { budget: ChatBudget | undefined }) {
  if (!budget) return null;
  const { remaining, reason } = budget;
  return (
    <p role="status" className="text-dense text-text-secondary lg:text-meta">
      {reason ?? `Agente de pago: ${remaining === 1 ? "queda 1 mensaje" : `quedan ${remaining} mensajes`} este mes.`}
    </p>
  );
}
