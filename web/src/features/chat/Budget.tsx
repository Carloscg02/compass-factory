import type { ChatBudget } from "./types";

/** What is left for an agent that costs money, when there is a limit. Each message uses one. */
export function BudgetNote({ budget }: { budget: ChatBudget | undefined }) {
  if (!budget) return null;
  const { remaining, reason } = budget;
  if (remaining === null && !reason) return null;
  return (
    <p role="status" className="text-dense text-text-secondary lg:text-meta">
      {reason ?? `Usa tu cuenta: ${remaining === 1 ? "queda 1 mensaje" : `quedan ${remaining} mensajes`} este mes.`}
    </p>
  );
}
