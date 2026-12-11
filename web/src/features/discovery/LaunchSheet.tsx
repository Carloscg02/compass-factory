import { useId, useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import type { MetaResponse, RoleRouting } from "@/api/types";
import { useConfirmDiscoverySession } from "@/hooks/useDiscovery";
import { Button } from "@/ui/Button";
import { SelectField, Toggle } from "@/ui/Field";
import { Sheet } from "@/ui/Sheet";
import { errorMessage } from "@/ui/States";

export function LaunchSheet({
  open,
  onClose,
  sessionId,
  meta,
}: {
  open: boolean;
  onClose: () => void;
  sessionId: string;
  meta?: MetaResponse;
}) {
  const formId = useId();
  const navigate = useNavigate();
  const confirmMutation = useConfirmDiscoverySession(sessionId);

  const workflows = meta?.workflows ?? [];
  const defaultWorkflow = meta?.default_workflow || workflows[0]?.name || "";
  const presetNames = Object.keys(meta?.presets ?? {});
  const roleEntries = Object.entries(meta?.effective_settings.roles ?? {});
  const registeredRunners = meta?.registered_runners ?? [];

  const [workflowName, setWorkflowName] = useState("");
  const [modelPreset, setModelPreset] = useState("");
  const [roleOverrides, setRoleOverrides] = useState<Record<string, RoleRouting>>({});
  const [pauseAfterSpec, setPauseAfterSpec] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const selectedWorkflow = workflowName || defaultWorkflow;

  function handleClose() {
    setSubmitError(null);
    confirmMutation.reset();
    onClose();
  }

  function handleRunnerChange(role: string, nextRunner: string, fallbackModel: string) {
    setRoleOverrides((prev) => {
      if (!nextRunner) {
        const next = { ...prev };
        delete next[role];
        return next;
      }
      const catalog = meta?.model_catalog[nextRunner] ?? [];
      const currentModel = prev[role]?.model;
      const nextModel =
        (currentModel && catalog.includes(currentModel) ? currentModel : catalog[0]) ??
        fallbackModel;
      return {
        ...prev,
        [role]: { runner: nextRunner, model: nextModel },
      };
    });
  }

  function handleModelChange(role: string, nextModel: string, fallbackRunner: string) {
    setRoleOverrides((prev) => {
      if (!nextModel) {
        const next = { ...prev };
        delete next[role];
        return next;
      }
      const runner = prev[role]?.runner || fallbackRunner;
      return {
        ...prev,
        [role]: { runner, model: nextModel },
      };
    });
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitError(null);

    const hasOverrides = Object.keys(roleOverrides).length > 0;
    try {
      const res = await confirmMutation.mutateAsync({
        workflow_name: selectedWorkflow || null,
        model_preset: modelPreset || null,
        role_overrides: hasOverrides ? roleOverrides : null,
        pause_after_spec: pauseAfterSpec,
      });
      onClose();
      navigate(`/tasks/${encodeURIComponent(res.task.task_id)}/thread`);
    } catch (err) {
      setSubmitError(errorMessage(err));
    }
  }

  return (
    <Sheet
      open={open}
      onClose={handleClose}
      title="Lanzar a fábrica"
      description="Configura workflow, modelo y pausa antes de crear la tarea."
      footer={
        <>
          <Button variant="ghost" onClick={handleClose} disabled={confirmMutation.isPending}>
            Cancelar
          </Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            busy={confirmMutation.isPending}
          >
            Confirmar y lanzar
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={handleSubmit} className="flex flex-col gap-4 px-4 py-4 lg:px-6">
        <SelectField
          label="Workflow"
          value={selectedWorkflow}
          onChange={(event) => setWorkflowName(event.target.value)}
          options={workflows.map((wf) => ({ value: wf.name, label: wf.name }))}
          disabled={workflows.length === 0 || confirmMutation.isPending}
        />

        <SelectField
          label="Preset de modelo"
          value={modelPreset}
          onChange={(event) => setModelPreset(event.target.value)}
          placeholder="Por defecto"
          options={presetNames.map((name) => ({ value: name, label: name }))}
          disabled={confirmMutation.isPending}
        />

        {roleEntries.length > 0 && (
          <div className="flex flex-col border-t border-border-subtle pt-3">
            <p className="mb-2 font-mono text-meta font-medium uppercase tracking-wide text-text-muted">
              Overrides por rol (opcional)
            </p>
            <div className="flex flex-col divide-y divide-border-subtle">
              {roleEntries.map(([role, effective]) => {
                const override = roleOverrides[role];
                const activeRunner = override?.runner || effective.runner;
                const catalog = meta?.model_catalog[activeRunner] ?? [];
                const modelChoices = catalog.includes(effective.model)
                  ? catalog
                  : [effective.model, ...catalog];
                return (
                  <div key={role} className="flex flex-col gap-2 py-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-meta font-medium text-text-primary">
                        {role}
                      </span>
                      <span className="font-mono text-meta text-text-muted">
                        base: {effective.runner}/{effective.model}
                      </span>
                    </div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      <SelectField
                        label={`Runner (${role})`}
                        value={override?.runner ?? ""}
                        onChange={(event) =>
                          handleRunnerChange(role, event.target.value, effective.model)
                        }
                        placeholder="Por defecto"
                        options={registeredRunners.map((runner) => ({
                          value: runner,
                          label: runner,
                        }))}
                        disabled={confirmMutation.isPending}
                      />
                      <SelectField
                        label={`Modelo (${role})`}
                        value={override?.model ?? ""}
                        onChange={(event) =>
                          handleModelChange(role, event.target.value, effective.runner)
                        }
                        placeholder="Por defecto"
                        options={modelChoices.map((model) => ({
                          value: model,
                          label: model,
                        }))}
                        disabled={confirmMutation.isPending}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        <div className="border-t border-border-subtle pt-3">
          <Toggle
            label="Pausar tras la spec"
            description="Detiene la ejecución al terminar la especificación para revisarla."
            checked={pauseAfterSpec}
            onChange={setPauseAfterSpec}
            disabled={confirmMutation.isPending}
          />
        </div>

        {submitError && (
          <p role="alert" className="text-meta text-signal-fail">
            {submitError}
          </p>
        )}
      </form>
    </Sheet>
  );
}
