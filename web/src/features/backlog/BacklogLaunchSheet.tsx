import { useId, useMemo, useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import type { BacklogItem, MetaResponse, OrderContract, RoleRouting } from "@/api/types";
import { LaunchConfigFields } from "@/features/discovery/LaunchConfigFields";
import { useLaunchBacklogItem } from "@/hooks/useBacklog";
import { useTasks } from "@/hooks/useTasks";
import { Button } from "@/ui/Button";
import { SelectField } from "@/ui/Field";
import { Sheet } from "@/ui/Sheet";
import { errorMessage } from "@/ui/States";
import { SignalLabel } from "@/ui/Status";

function findPreviousSiblingTaskId(item: BacklogItem, siblings: BacklogItem[]): string {
  if (!item.parent_id || siblings.length === 0) return "";
  const sorted = [...siblings].sort((a, b) => a.position - b.position);
  const currentIdx = sorted.findIndex((s) => s.item_id === item.item_id);
  const upperBound = currentIdx >= 0 ? currentIdx : sorted.length;
  for (let i = upperBound - 1; i >= 0; i -= 1) {
    const candidate = sorted[i];
    if (candidate.task_id) {
      return candidate.task_id;
    }
  }
  return "";
}

function ContractSummary({ contract }: { contract: OrderContract }) {
  return (
    <section
      aria-label="Contrato del encargo"
      className="flex flex-col gap-2 border-b border-border-subtle pb-3 text-meta text-text-secondary"
    >
      <SignalLabel tone={contract.confirmed ? "pass" : "attention"}>
        {contract.confirmed ? "Contrato completo" : "Trabajo asistido"}
      </SignalLabel>
      {contract.confirmed ? (
        <p>Lo acordado queda congelado al lanzar.</p>
      ) : (
        <>
          <p>Puedes lanzarla. No se fusionará sin tu aprobación.</p>
          <ul className="list-disc pl-4">
            {contract.gaps.map((gap) => (
              <li key={gap} className="break-words">
                {gap}
              </li>
            ))}
          </ul>
        </>
      )}
      {contract.surfaces && contract.surfaces.length > 0 && (
        <p>
          Podrá cambiar:{" "}
          <span className="font-mono wrap-anywhere text-text-primary">
            {contract.surfaces.join(", ")}
          </span>
        </p>
      )}
      {contract.open_decisions.length > 0 && (
        <>
          <p>Se detendrá antes de implementar para que decidas:</p>
          <ul className="list-disc pl-4">
            {contract.open_decisions.map((decision) => (
              <li key={decision} className="break-words">
                {decision}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function BacklogLaunchForm({
  item,
  siblings,
  meta,
  contract,
  onClose,
}: {
  contract?: OrderContract | null;
  item: BacklogItem;
  siblings: BacklogItem[];
  meta?: MetaResponse;
  onClose: () => void;
}) {
  const formId = useId();
  const navigate = useNavigate();
  const launchMutation = useLaunchBacklogItem();
  const tasksQuery = useTasks({ repo: item.repo_alias, limit: 50 });

  const defaultWorkflow = meta?.default_workflow || meta?.workflows[0]?.name || "";
  const initialDepTaskId = useMemo(
    () => findPreviousSiblingTaskId(item, siblings),
    [item, siblings],
  );

  const [workflowName, setWorkflowName] = useState("");
  const [modelPreset, setModelPreset] = useState("");
  const [roleOverrides, setRoleOverrides] = useState<Record<string, RoleRouting>>({});
  const [pauseAfterSpec, setPauseAfterSpec] = useState(false);
  const [dependsOnTaskId, setDependsOnTaskId] = useState(initialDepTaskId);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const selectedWorkflow = workflowName || defaultWorkflow;

  const taskOptions = useMemo(() => {
    const seen = new Set<string>();
    const options: { value: string; label: string }[] = [];

    for (const sib of siblings) {
      if (sib.task_id && !seen.has(sib.task_id)) {
        seen.add(sib.task_id);
        options.push({
          value: sib.task_id,
          label: `${sib.title} (${sib.task_id})`,
        });
      }
    }

    for (const task of tasksQuery.data ?? []) {
      if (!seen.has(task.task_id)) {
        seen.add(task.task_id);
        options.push({
          value: task.task_id,
          label: `${task.title} (${task.task_id})`,
        });
      }
    }

    return options;
  }, [siblings, tasksQuery.data]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitError(null);

    const hasOverrides = Object.keys(roleOverrides).length > 0;
    try {
      const res = await launchMutation.mutateAsync({
        itemId: item.item_id,
        body: {
          workflow_name: selectedWorkflow || null,
          model_preset: modelPreset || null,
          role_overrides: hasOverrides ? roleOverrides : null,
          pause_after_spec: pauseAfterSpec,
          depends_on_task_id: dependsOnTaskId || null,
        },
      });
      onClose();
      navigate(`/tasks/${encodeURIComponent(res.task.task_id)}/thread`);
    } catch (err) {
      setSubmitError(errorMessage(err));
    }
  }

  return (
    <>
      <form id={formId} onSubmit={handleSubmit} className="flex flex-col gap-4 px-4 py-4 lg:px-6">
        {contract && <ContractSummary contract={contract} />}
        <LaunchConfigFields
          meta={meta}
          workflowName={workflowName}
          onWorkflowChange={setWorkflowName}
          modelPreset={modelPreset}
          onModelPresetChange={setModelPreset}
          roleOverrides={roleOverrides}
          onRoleOverridesChange={setRoleOverrides}
          pauseAfterSpec={pauseAfterSpec}
          onPauseAfterSpecChange={setPauseAfterSpec}
          disabled={launchMutation.isPending}
        />

        <div className="border-t border-border-subtle pt-3">
          <SelectField
            label="Depende de (tarea opcional)"
            value={dependsOnTaskId}
            onChange={(event) => setDependsOnTaskId(event.target.value)}
            placeholder="Sin dependencia"
            options={taskOptions}
            disabled={launchMutation.isPending}
            hint={
              initialDepTaskId
                ? "Preseleccionada la tarea hermana anterior en la fase."
                : undefined
            }
          />
        </div>

        {submitError && (
          <p role="alert" className="text-meta text-signal-fail">
            {submitError}
          </p>
        )}
      </form>
      <div className="flex items-center justify-end gap-2 border-t border-border-subtle px-4 py-3 lg:px-6">
        <Button variant="ghost" onClick={onClose} disabled={launchMutation.isPending}>
          Cancelar
        </Button>
        <Button type="submit" form={formId} variant="primary" busy={launchMutation.isPending}>
          Confirmar y lanzar
        </Button>
      </div>
    </>
  );
}

export function BacklogLaunchSheet({
  open,
  onClose,
  item,
  siblings,
  meta,
  contract,
}: {
  contract?: OrderContract | null;
  open: boolean;
  onClose: () => void;
  item: BacklogItem;
  siblings: BacklogItem[];
  meta?: MetaResponse;
}) {
  return (
    <Sheet
      open={open}
      onClose={onClose}
      title="Lanzar a fábrica"
      description="Configura workflow, modelo, pausa y dependencia antes de encolar la tarea."
    >
      {open && (
        <BacklogLaunchForm
          key={`${item.item_id}-${open ? "open" : "closed"}`}
          item={item}
          siblings={siblings}
          meta={meta}
          contract={contract}
          onClose={onClose}
        />
      )}
    </Sheet>
  );
}
