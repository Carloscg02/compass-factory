import { useMemo, useState } from "react";
import { useNavigate } from "react-router";
import type { BacklogItem, MetaResponse, RoleRouting } from "@/api/types";
import { LaunchActions, LaunchError, OrderContractView } from "@/features/contract/OrderContractView";
import { useOrderContract } from "@/features/contract/useOrderContract";
import { LaunchConfigFields } from "@/features/discovery/LaunchConfigFields";
import { useLaunchBacklogItem } from "@/hooks/useBacklog";
import { useTasks } from "@/hooks/useTasks";
import { Disclosure } from "@/ui/Disclosure";
import { SelectField } from "@/ui/Field";
import { Sheet } from "@/ui/Sheet";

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

function BacklogLaunchForm({
  item,
  siblings,
  meta,
  onClose,
}: {
  item: BacklogItem;
  siblings: BacklogItem[];
  meta?: MetaResponse;
  onClose: () => void;
}) {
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
  const [enableRefuter, setEnableRefuter] = useState(false);
  const [dependsOnTaskId, setDependsOnTaskId] = useState(initialDepTaskId);
  const [submitError, setSubmitError] = useState<unknown>(null);
  const [submitting, setSubmitting] = useState<"confirm" | "assisted" | null>(null);
  const [optionsOpen, setOptionsOpen] = useState(false);
  const contract = useOrderContract({ item_id: item.item_id });
  const busy = submitting !== null;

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

  async function launch(confirm: boolean) {
    setSubmitError(null);
    setSubmitting(confirm ? "confirm" : "assisted");
    const hasOverrides = Object.keys(roleOverrides).length > 0;
    try {
      const { submission } = await contract.prepare(confirm);
      const res = await launchMutation.mutateAsync({
        itemId: item.item_id,
        body: {
          workflow_name: selectedWorkflow || null,
          model_preset: modelPreset || null,
          role_overrides: hasOverrides ? roleOverrides : null,
          pause_after_spec: pauseAfterSpec,
          ...(enableRefuter ? { enable_refuter: true } : {}),
          depends_on_task_id: dependsOnTaskId || null,
          contract: submission,
        },
      });
      onClose();
      navigate(`/tasks/${encodeURIComponent(res.task.task_id)}/thread`);
    } catch (err) {
      setSubmitError(err);
    } finally {
      setSubmitting(null);
    }
  }


  return (
    <>
      <form
        onSubmit={(event) => event.preventDefault()}
        className="flex flex-col gap-4 px-4 py-4 lg:px-6"
      >
        <OrderContractView contract={contract} disabled={busy} />
        <Disclosure summary="Opciones de ejecución" open={optionsOpen} onOpenChange={setOptionsOpen}>
          <div className="flex min-w-0 flex-col gap-4 pb-2">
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
              enableRefuter={enableRefuter}
              onEnableRefuterChange={setEnableRefuter}
              disabled={busy}
            />

            <div className="border-t border-border-subtle pt-3">
              <SelectField
                label="Depende de (tarea opcional)"
                value={dependsOnTaskId}
                onChange={(event) => setDependsOnTaskId(event.target.value)}
                placeholder="Sin dependencia"
                options={taskOptions}
                disabled={busy}
                hint={
                  initialDepTaskId
                    ? "Preseleccionada la tarea hermana anterior en la fase."
                    : undefined
                }
              />
            </div>
          </div>
        </Disclosure>
        <LaunchError
          error={submitError}
          onReload={() => {
            setSubmitError(null);
            contract.reload();
          }}
        />
      </form>
      <LaunchActions
        contract={contract}
        submitting={submitting}
        onConfirm={() => void launch(true)}
        onAssisted={() => void launch(false)}
      />
    </>
  );
}

export function BacklogLaunchSheet({
  open,
  onClose,
  item,
  siblings,
  meta,
}: {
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
      description="Revisa lo acordado antes de empezar."
    >
      {open && (
        <BacklogLaunchForm
          key={`${item.item_id}-${open ? "open" : "closed"}`}
          item={item}
          siblings={siblings}
          meta={meta}
          onClose={onClose}
        />
      )}
    </Sheet>
  );
}
