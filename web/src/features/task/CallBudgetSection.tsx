import type { CallBudget } from "@/api/types";
import { Section } from "@/ui/Layout";
import { SignalGlyph } from "@/ui/Status";

export function CallBudgetSection({ budget }: { budget?: CallBudget | null }) {
  const remaining = budget?.remaining ?? budget?.order_remaining ?? 0;
  const used = budget?.used ?? 0;
  const limit = budget?.limit ?? used + remaining;

  return (
    <Section id="thread-call-budget" title="Presupuesto de llamadas">
      <div className="min-w-0 border-b border-border-subtle px-4 py-3 text-dense lg:px-6">
        {!budget ? (
          <p className="text-text-secondary">Saldo no disponible</p>
        ) : (
          <div className="flex min-w-0 flex-col gap-2">
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-text-primary">
              <span className="num font-mono">
                Usadas: {used} de {limit} llamadas
              </span>
              <span className="num font-mono">Faltan: {remaining} llamadas</span>
            </div>
            <p className="num text-text-secondary">
              {budget.uncertain} llamadas sin uso confirmado
            </p>
            <p className="text-text-secondary">
              El proveedor no garantiza un máximo de tokens por llamada.
            </p>
            {budget.reason && (
              <div className="flex min-w-0 items-start gap-2 text-signal-attention">
                <SignalGlyph tone="attention" className="mt-1 shrink-0" />
                <p className="wrap-anywhere">{budget.reason}</p>
              </div>
            )}
            {budget.resume && <p className="wrap-anywhere text-text-secondary">{budget.resume}</p>}
          </div>
        )}
      </div>
    </Section>
  );
}
