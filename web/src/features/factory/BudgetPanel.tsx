import { useState } from "react";
import { useMeta } from "@/hooks/useMeta";
import { usePatchBudgetSettings } from "@/hooks/useMetrics";
import { Button } from "@/ui/Button";
import { TextField } from "@/ui/Field";
import { EmptyState, QueryState, SkeletonRows, errorMessage } from "@/ui/States";

function BudgetPanelContent({ current }: { current: number }) {
  const patchMutation = usePatchBudgetSettings();
  const [draft, setDraft] = useState(String(current));

  const parsed = Number(draft);
  const valid = Number.isInteger(parsed) && parsed >= 1 && parsed <= 1000;
  const changed = valid && parsed !== current;

  return (
    <form
      className="flex min-w-0 flex-col gap-3 border-b border-border-subtle px-4 py-4 lg:flex-row lg:items-end lg:px-6"
      onSubmit={(event) => {
        event.preventDefault();
        if (!changed || patchMutation.isPending) return;
        patchMutation.mutate({ max_order_calls: parsed });
      }}
    >
      <TextField
        label="Llamadas por tarea"
        type="number"
        min={1}
        max={1000}
        inputMode="numeric"
        className="min-w-0 flex-1 sm:max-w-xs"
        value={draft}
        disabled={patchMutation.isPending}
        hint="Valor por defecto para cada tarea nueva. 10 por defecto."
        error={valid ? null : "Indica un número entero entre 1 y 1000."}
        onChange={(event) => setDraft(event.target.value)}
      />
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="submit"
          variant="primary"
          size="sm"
          disabled={!changed}
          busy={patchMutation.isPending}
        >
          Guardar límite
        </Button>
        {patchMutation.isSuccess && (
          <span role="status" className="text-meta text-text-secondary">
            Límite guardado.
          </span>
        )}
        {patchMutation.isError && (
          <span role="alert" className="text-meta text-signal-fail">
            {errorMessage(patchMutation.error)}
          </span>
        )}
      </div>
    </form>
  );
}

export function BudgetPanel() {
  const metaQuery = useMeta();

  return (
    <QueryState
      query={metaQuery}
      isEmpty={(meta) => !meta}
      loading={<SkeletonRows count={1} label="Cargando límite de llamadas" />}
      empty={
        <EmptyState
          compact
          title="Sin límite disponible"
          description="No se recibió la configuración de llamadas desde el servidor."
        />
      }
      errorTitle="No se pudo cargar el límite de llamadas"
    >
      {(meta) => (
        <BudgetPanelContent
          key={meta.budget?.max_order_calls ?? meta.budget?.default_max_order_calls ?? 10}
          current={meta.budget?.max_order_calls ?? meta.budget?.default_max_order_calls ?? 10}
        />
      )}
    </QueryState>
  );
}
