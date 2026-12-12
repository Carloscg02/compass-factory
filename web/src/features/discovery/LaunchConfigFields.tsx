import type { MetaResponse, RoleRouting } from "@/api/types";
import { SelectField, Toggle } from "@/ui/Field";

export interface LaunchConfigFieldsProps {
  meta?: MetaResponse;
  workflowName: string;
  onWorkflowChange: (value: string) => void;
  modelPreset: string;
  onModelPresetChange: (value: string) => void;
  roleOverrides: Record<string, RoleRouting>;
  onRoleOverridesChange: (next: Record<string, RoleRouting>) => void;
  pauseAfterSpec: boolean;
  onPauseAfterSpecChange: (checked: boolean) => void;
  disabled?: boolean;
}

/**
 * Shared workflow / model preset / role override / pause fields reused by
 * Discovery LaunchSheet and BacklogLaunchSheet.
 */
export function LaunchConfigFields({
  meta,
  workflowName,
  onWorkflowChange,
  modelPreset,
  onModelPresetChange,
  roleOverrides,
  onRoleOverridesChange,
  pauseAfterSpec,
  onPauseAfterSpecChange,
  disabled = false,
}: LaunchConfigFieldsProps) {
  const workflows = meta?.workflows ?? [];
  const defaultWorkflow = meta?.default_workflow || workflows[0]?.name || "";
  const selectedWorkflow = workflowName || defaultWorkflow;
  const presetNames = Object.keys(meta?.presets ?? {});
  const roleEntries = Object.entries(meta?.effective_settings.roles ?? {});
  const registeredRunners = meta?.registered_runners ?? [];

  function handleRunnerChange(role: string, nextRunner: string, fallbackModel: string) {
    if (!nextRunner) {
      const next = { ...roleOverrides };
      delete next[role];
      onRoleOverridesChange(next);
      return;
    }
    const catalog = meta?.model_catalog[nextRunner] ?? [];
    const currentModel = roleOverrides[role]?.model;
    const nextModel =
      (currentModel && catalog.includes(currentModel) ? currentModel : catalog[0]) ?? fallbackModel;
    onRoleOverridesChange({
      ...roleOverrides,
      [role]: { runner: nextRunner, model: nextModel },
    });
  }

  function handleModelChange(role: string, nextModel: string, fallbackRunner: string) {
    if (!nextModel) {
      const next = { ...roleOverrides };
      delete next[role];
      onRoleOverridesChange(next);
      return;
    }
    const runner = roleOverrides[role]?.runner || fallbackRunner;
    onRoleOverridesChange({
      ...roleOverrides,
      [role]: { runner, model: nextModel },
    });
  }

  return (
    <>
      <SelectField
        label="Workflow"
        value={selectedWorkflow}
        onChange={(event) => onWorkflowChange(event.target.value)}
        options={workflows.map((wf) => ({ value: wf.name, label: wf.name }))}
        disabled={workflows.length === 0 || disabled}
      />

      <SelectField
        label="Preset de modelo"
        value={modelPreset}
        onChange={(event) => onModelPresetChange(event.target.value)}
        placeholder="Por defecto"
        options={presetNames.map((name) => ({ value: name, label: name }))}
        disabled={disabled}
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
                      disabled={disabled}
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
                      disabled={disabled}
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
          onChange={onPauseAfterSpecChange}
          disabled={disabled}
        />
      </div>
    </>
  );
}
