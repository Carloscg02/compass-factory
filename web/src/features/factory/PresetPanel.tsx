import { reasoningOptions, splitModel, withEffort } from "./modelRouting";
import { useState } from "react";
import type { MetaResponse } from "@/api/types";
import { useMeta } from "@/hooks/useMeta";
import { usePatchModelSettings } from "@/hooks/useMetrics";
import { Button } from "@/ui/Button";
import { SelectField, TextField } from "@/ui/Field";
import { EmptyState, QueryState, SkeletonRows, errorMessage } from "@/ui/States";

function CustomModelField({
  role,
  runner,
  model,
  disabled,
  onCommit,
}: {
  role: string;
  runner: string;
  model: string;
  disabled: boolean;
  onCommit: (nextModel: string) => void;
}) {
  const [draft, setDraft] = useState(model);
  const [editing, setEditing] = useState(false);
  const displayed = editing ? draft : model;

  return (
    <TextField
      label={`Modelo para ${role}`}
      value={displayed}
      disabled={disabled}
      placeholder={`Modelo para ${runner}`}
      onFocus={() => {
        setDraft(model);
        setEditing(true);
      }}
      onChange={(event) => setDraft(event.target.value)}
      onBlur={() => {
        setEditing(false);
        const trimmed = draft.trim();
        if (trimmed && trimmed !== model) {
          onCommit(trimmed);
        }
      }}
      onKeyDown={(event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          event.currentTarget.blur();
        }
      }}
    />
  );
}

function PresetPanelContent({ meta }: { meta: MetaResponse }) {
  const patchMutation = usePatchModelSettings();

  const presetOptions = Object.entries(meta.presets).map(([name, preset]) => ({
    value: name,
    label: preset.description ? `${name} — ${preset.description}` : name,
  }));

  const roleEntries = Object.entries(meta.effective_settings.roles);
  const hasOverrides = roleEntries.some(([, setting]) => setting.source === "override");

  function handlePresetChange(nextPreset: string) {
    if (!nextPreset) {
      patchMutation.mutate({ clear_preset: true });
    } else {
      patchMutation.mutate({ active_preset: nextPreset });
    }
  }

  function handleRunnerChange(role: string, nextRunner: string, currentModel: string) {
    const catalog = meta.model_catalog[nextRunner] ?? [];
    const nextModel =
      (catalog.includes(currentModel) ? currentModel : catalog[0]) ?? "default";
    patchMutation.mutate({
      role_overrides: {
        [role]: { runner: nextRunner, model: nextModel },
      },
    });
  }

  function handleModelChange(role: string, currentRunner: string, nextModel: string) {
    patchMutation.mutate({
      role_overrides: {
        [role]: { runner: currentRunner, model: nextModel },
      },
    });
  }

  return (
    <div className="min-w-0">
      <div className="flex flex-col gap-3 border-b border-border-subtle px-4 py-4 lg:px-6">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <SelectField
            label="Preset activo"
            className="min-w-0 flex-1 sm:max-w-sm"
            value={meta.effective_settings.active_preset ?? ""}
            onChange={(event) => handlePresetChange(event.target.value)}
            placeholder="Ninguno (config base)"
            options={presetOptions}
          />
          <Button
            variant="secondary"
            size="sm"
            disabled={!hasOverrides || patchMutation.isPending}
            onClick={() => patchMutation.mutate({ reset_role_overrides: true })}
          >
            Restablecer overrides
          </Button>
        </div>

        {patchMutation.isError && (
          <p role="alert" className="text-meta text-signal-fail">
            {errorMessage(patchMutation.error)}
          </p>
        )}
      </div>

      {roleEntries.length === 0 ? (
        <EmptyState
          compact
          title="Sin roles configurados"
          description="No se han definido roles en la configuración de modelos."
        />
      ) : (
        <div className="divide-y divide-border-subtle border-b border-border-subtle">
          {roleEntries.map(([role, setting]) => {
            const runnerList = meta.registered_runners.includes(setting.runner)
              ? meta.registered_runners
              : [setting.runner, ...meta.registered_runners];
            const { base, effort } = splitModel(setting);
            const catalog = meta.model_catalog[setting.runner] ?? [];
            const modelOptions =
              catalog.length > 0
                ? catalog.includes(base)
                  ? catalog
                  : [base, ...catalog]
                : [];

            return (
              <div
                key={role}
                className="flex flex-col gap-3 px-4 py-3 lg:flex-row lg:items-end lg:gap-4 lg:px-6"
              >
                <div className="flex min-w-0 items-center justify-between gap-2 lg:w-44 lg:shrink-0 lg:flex-col lg:items-start lg:justify-center lg:self-center">
                  <span className="font-mono text-dense font-medium text-text-primary">
                    {role}
                  </span>
                  <span className="font-mono text-meta uppercase tracking-wide text-text-muted">
                    {setting.source}
                  </span>
                </div>

                <div className="grid min-w-0 flex-1 grid-cols-1 gap-3 sm:grid-cols-2">
                  <SelectField
                    label={`Runner para ${role}`}
                    value={setting.runner}
                    disabled={patchMutation.isPending}
                    onChange={(event) =>
                      handleRunnerChange(role, event.target.value, setting.model)
                    }
                    options={runnerList.map((runner) => ({ value: runner, label: runner }))}
                  />

                  {modelOptions.length > 0 ? (
                    <SelectField
                      label={`Modelo para ${role}`}
                      value={base}
                      disabled={patchMutation.isPending}
                      onChange={(event) =>
                        handleModelChange(role, setting.runner, withEffort(event.target.value, effort))
                      }
                      options={modelOptions.map((model) => ({ value: model, label: model }))}
                    />
                  ) : (
                    <CustomModelField
                      role={role}
                      runner={setting.runner}
                      model={base}
                      disabled={patchMutation.isPending}
                      onCommit={(nextModel) => handleModelChange(role, setting.runner, withEffort(nextModel, effort))}
                    />
                  )}
                  {setting.runner === "codex" && (
                    <SelectField
                      label={`Razonamiento para ${role}`}
                      value={effort}
                      options={reasoningOptions}
                      disabled={patchMutation.isPending}
                      onChange={(event) =>
                        handleModelChange(role, setting.runner, withEffort(base, event.target.value))
                      }
                    />
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function PresetPanel() {
  const metaQuery = useMeta();

  return (
    <QueryState
      query={metaQuery}
      isEmpty={(meta) => !meta}
      loading={<SkeletonRows count={4} label="Cargando configuración de modelos" />}
      empty={
        <EmptyState
          title="Sin configuración disponible"
          description="No se recibió metadata de modelos desde el servidor."
        />
      }
      errorTitle="No se pudo cargar la configuración de modelos"
    >
      {(meta) => <PresetPanelContent meta={meta} />}
    </QueryState>
  );
}
