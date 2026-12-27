import { useId, useState, type FormEvent } from "react";
import type { MetaResponse, RoleRouting, TaskRetryDiagnostics } from "@/api/types";
import { reasoningOptions, splitModel, withEffort } from "@/features/factory/modelRouting";
import {
  getWorkflowRoleSpecs,
  pruneRoleOverridesForWorkflow,
} from "@/features/factory/workflowRoles";
import { useRetryTask } from "@/hooks/useTaskDetail";
import { Button } from "@/ui/Button";
import { SelectField, TextField } from "@/ui/Field";
import { OptionRows, type OptionRow } from "@/ui/OptionRows";
import { Sheet } from "@/ui/Sheet";
import { errorMessage } from "@/ui/States";

function RetryTaskForm({
  taskId,
  diagnostics,
  meta,
  workflowName,
  enableRefuter,
  onClose,
}: {
  taskId: string;
  diagnostics: TaskRetryDiagnostics;
  meta?: MetaResponse;
  workflowName?: string;
  enableRefuter?: boolean;
  onClose: () => void;
}) {
  const formId = useId();
  const retryMutation = useRetryTask(taskId);
  const [targetStage, setTargetStage] = useState<string>(
    diagnostics.recommended_stage ?? diagnostics.target_options[0]?.stage_id ?? "",
  );
  const [worktreeRecovery, setWorktreeRecovery] = useState<string>(
    diagnostics.integrity.worktree_exists
      ? ""
      : (diagnostics.integrity.recovery_options[0] ?? ""),
  );
  const [roleOverrides, setRoleOverrides] = useState<Record<string, RoleRouting>>(
    diagnostics.current_role_overrides ?? {},
  );
  const [note, setNote] = useState("");
  const pause = diagnostics.pause ?? null;
  const [corrections, setCorrections] = useState("1");
  const [submitError, setSubmitError] = useState<string | null>(null);

  const stageOptions: OptionRow<string>[] = diagnostics.target_options.map((opt) => ({
    value: opt.stage_id,
    title: opt.label,
    description: opt.description,
    hint: opt.recommended ? "recomendada" : undefined,
  }));

  const recoveryOptions: OptionRow<string>[] = diagnostics.integrity.recovery_options.map((opt) =>
    opt === "reattach"
      ? {
          value: "reattach",
          title: "Reacoplar worktree a la rama existente",
          description: `Conserva los commits previos en ${diagnostics.recoverable_changes.branch_name ?? "la rama"} sin sobrescribir cambios.`,
          hint: "recomendada",
        }
      : {
          value: "recreate",
          title: "Crear worktree nuevo desde la revisión base",
          description: "La rama previa no existe; inicia un worktree limpio sin descartar historial ni consumos.",
        },
  );

  const resolvedWorkflow = workflowName ?? diagnostics.workflow_name ?? undefined;
  const resolvedRefuter = enableRefuter ?? diagnostics.enable_refuter ?? false;
  const roleSpecs = getWorkflowRoleSpecs(resolvedWorkflow, meta, {
    includeRefuter: resolvedRefuter,
  });
  const registeredRunners = meta?.registered_runners ?? [];

  function handleRunnerChange(role: string, nextRunner: string) {
    if (!nextRunner) {
      const next = { ...roleOverrides };
      delete next[role];
      setRoleOverrides(next);
      return;
    }
    const catalog = meta?.model_catalog[nextRunner] ?? [];
    const currentModel = roleOverrides[role]?.model;
    const nextModel =
      (currentModel && catalog.includes(currentModel) ? currentModel : catalog[0]) ?? "default";
    setRoleOverrides({
      ...roleOverrides,
      [role]: { runner: nextRunner, model: nextModel },
    });
  }

  function handleModelChange(role: string, nextModel: string, fallbackRunner: string) {
    if (!nextModel) {
      const next = { ...roleOverrides };
      delete next[role];
      setRoleOverrides(next);
      return;
    }
    const runner = roleOverrides[role]?.runner || fallbackRunner;
    setRoleOverrides({
      ...roleOverrides,
      [role]: { runner, model: nextModel },
    });
  }

  const missingWorktreeBlocked =
    !diagnostics.integrity.worktree_exists && !worktreeRecovery;
  const blocked =
    !diagnostics.dependency_met ||
    !diagnostics.integrity.workflow_available ||
    diagnostics.integrity.has_merge_conflict ||
    !diagnostics.integrity.base_ref_resolvable ||
    missingWorktreeBlocked ||
    !targetStage;

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (blocked || retryMutation.isPending) return;
    setSubmitError(null);
    const visibleOverrides = pruneRoleOverridesForWorkflow(
      roleOverrides,
      roleSpecs.map((spec) => spec.role),
    );
    try {
      await retryMutation.mutateAsync({
        target_stage: targetStage,
        note: note.trim() || null,
        role_overrides: Object.keys(visibleOverrides).length > 0 ? visibleOverrides : null,
        requested_by: "kband",
        worktree_recovery: worktreeRecovery || null,
        ...(pause ? { pause_id: pause.id, max_corrections: Number(corrections) } : {}),
      });
      onClose();
    } catch (err) {
      setSubmitError(errorMessage(err));
    }
  }

  return (
    <>
      <form id={formId} onSubmit={handleSubmit} className="flex flex-col">
        {diagnostics.dependency_error && (
          <p role="alert" className="border-b border-border-subtle px-4 py-3 text-meta text-signal-fail lg:px-6">
            {diagnostics.dependency_error}
          </p>
        )}

        {diagnostics.integrity.issues.length > 0 && (
          <div role="alert" className="border-b border-border-subtle px-4 py-3 text-meta text-signal-attention lg:px-6">
            {diagnostics.integrity.issues.map((issue) => (
              <p key={issue}>{issue}</p>
            ))}
          </div>
        )}

        <div className="border-b border-border-subtle px-4 py-3 lg:px-6">
          <p className="font-mono text-meta uppercase tracking-wide text-text-muted">
            // Etapa destino ({diagnostics.failure_cause})
          </p>
          <p className="mt-1 text-dense text-text-secondary">
            {diagnostics.recommended_reason}
          </p>
        </div>

        {pause && (
          <div className="border-b border-border-subtle px-4 py-3 lg:px-6">
            <SelectField
              label="Correcciones permitidas"
              hint="Se pausará antes si la causa se repite sin avanzar o aparece un fallo crítico nuevo."
              value={corrections}
              options={Array.from({ length: pause.max_corrections }, (_, index) => ({
                value: String(index + 1),
                label: String(index + 1),
              }))}
              disabled={retryMutation.isPending}
              onChange={(event) => setCorrections(event.target.value)}
            />
          </div>
        )}

        <OptionRows
          name={`retry-stage-${taskId}`}
          legend="Etapa destino"
          hideLegend
          numbered
          options={stageOptions}
          value={targetStage}
          onChange={setTargetStage}
          disabled={retryMutation.isPending}
        />

        {!diagnostics.integrity.worktree_exists && recoveryOptions.length > 0 && (
          <div className="border-b border-border-subtle">
            <p className="px-4 pt-3 font-mono text-meta uppercase tracking-wide text-text-muted lg:px-6">
              // Recuperación de worktree
            </p>
            <OptionRows
              name={`retry-wt-${taskId}`}
              legend="Recuperación de worktree"
              hideLegend
              options={recoveryOptions}
              value={worktreeRecovery}
              onChange={setWorktreeRecovery}
              disabled={retryMutation.isPending}
            />
          </div>
        )}

        {roleSpecs.length > 0 && (
          <div className="flex flex-col border-b border-border-subtle px-4 py-3 lg:px-6">
            <p className="mb-2 font-mono text-meta font-medium uppercase tracking-wide text-text-muted">
              Overrides por rol para esta tarea (opcional)
            </p>
            <div className="flex flex-col divide-y divide-border-subtle">
              {roleSpecs.map((spec) => {
                const role = spec.role;
                const effective = meta?.effective_settings.roles[role] ?? {
                  runner: registeredRunners[0] ?? "agy",
                  model: "default",
                  source: "default",
                };
                const override = roleOverrides[role];
                const activeRunner = override?.runner || effective.runner;
                const { base, effort } = splitModel(override ?? effective);
                const catalog = meta?.model_catalog[activeRunner] ?? [];
                const modelChoices = catalog.includes(base) ? catalog : [base, ...catalog];
                const stageMeta = spec.stages.length > 0 ? spec.stages.join(", ") : null;
                return (
                  <div key={role} className="flex flex-col gap-2 py-2.5">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <div className="flex flex-wrap items-baseline gap-2">
                        <span className="font-mono text-meta font-medium text-text-primary">
                          {role}
                        </span>
                        {stageMeta && (
                          <span className="font-mono text-meta text-text-muted">
                            {stageMeta}
                          </span>
                        )}
                      </div>
                      <span className="font-mono text-meta text-text-muted">
                        base: {effective.runner}/{effective.model}
                      </span>
                    </div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      <SelectField
                        label={`Runner (${role})`}
                        value={override?.runner ?? ""}
                        onChange={(event) => handleRunnerChange(role, event.target.value)}
                        placeholder="Por defecto"
                        options={registeredRunners.map((runner) => ({
                          value: runner,
                          label: runner,
                        }))}
                        disabled={retryMutation.isPending}
                      />
                      <SelectField
                        label={`Modelo (${role})`}
                        value={override ? base : ""}
                        onChange={(event) =>
                          handleModelChange(role, withEffort(event.target.value, effort), activeRunner)
                        }
                        placeholder="Por defecto"
                        options={modelChoices.map((model) => ({
                          value: model,
                          label: model,
                        }))}
                        disabled={retryMutation.isPending}
                      />
                      {activeRunner === "codex" && (
                        <SelectField
                          label={`Razonamiento (${role})`}
                          value={effort}
                          options={reasoningOptions}
                          disabled={retryMutation.isPending}
                          onChange={(event) =>
                            handleModelChange(role, withEffort(base, event.target.value), activeRunner)
                          }
                        />
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        <div className="px-4 py-3 lg:px-6">
          <TextField
            label="Nota para el reintento (opcional)"
            value={note}
            disabled={retryMutation.isPending}
            placeholder="Ej. Aplicar fix del informe sin tocar otros módulos"
            onChange={(event) => setNote(event.target.value)}
          />
          {submitError && (
            <p role="alert" className="mt-2 text-meta text-signal-fail">
              {submitError}
            </p>
          )}
        </div>
      </form>

      <div className="flex items-center justify-end gap-2 border-t border-border-subtle px-4 py-3 lg:px-6">
        <Button variant="ghost" onClick={onClose} disabled={retryMutation.isPending}>
          Cancelar
        </Button>
        <Button
          type="submit"
          form={formId}
          variant="primary"
          disabled={blocked}
          busy={retryMutation.isPending}
        >
          {pause ? "Continuar con tope" : "Confirmar reintento"}
        </Button>
      </div>
    </>
  );
}

export function RetryTaskSheet({
  open,
  onClose,
  taskId,
  diagnostics,
  meta,
  workflowName,
  enableRefuter,
}: {
  open: boolean;
  onClose: () => void;
  taskId: string;
  diagnostics: TaskRetryDiagnostics;
  meta?: MetaResponse;
  workflowName?: string;
  enableRefuter?: boolean;
}) {
  return (
    <Sheet
      open={open}
      onClose={onClose}
      title={diagnostics.pause ? "Continuar tras la pausa" : "Recuperar y reintentar tarea"}
      description={`Etapa fallida: ${diagnostics.failed_stage} · conserva rama, worktree, archivos y consumos.`}
    >
      {open && (
        <RetryTaskForm
          key={`${taskId}-${diagnostics.failed_stage}-${diagnostics.pause?.id ?? 0}`}
          taskId={taskId}
          diagnostics={diagnostics}
          meta={meta}
          workflowName={workflowName}
          enableRefuter={enableRefuter}
          onClose={onClose}
        />
      )}
    </Sheet>
  );
}
