import { useId, useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import type { RoleRouting } from "@/api/types";
import { LaunchConfigFields } from "@/features/discovery/LaunchConfigFields";
import { withRepoWorkflows } from "@/features/factory/workflowRoles";
import { useMeta } from "@/hooks/useMeta";
import { useCreateTask } from "@/hooks/useTaskDetail";
import { Button } from "@/ui/Button";
import { SelectField, TextArea, TextField } from "@/ui/Field";
import { Sheet } from "@/ui/Sheet";
import { errorMessage } from "@/ui/States";

/**
 * Sheet for creating a new factory task (`POST /api/tasks`) from metadata
 * supplied by `GET /api/meta`.
 */
export function NewTaskSheet({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const formId = useId();
  const navigate = useNavigate();
  const metaQuery = useMeta();
  const createMutation = useCreateTask();

  const repos = metaQuery.data?.repos ?? [];

  const [repoAlias, setRepoAlias] = useState("");
  const [title, setTitle] = useState("");
  const [contextBrief, setContextBrief] = useState("");
  const [workflowName, setWorkflowName] = useState("");
  const [modelPreset, setModelPreset] = useState("");
  const [roleOverrides, setRoleOverrides] = useState<Record<string, RoleRouting>>({});
  const [pauseAfterSpec, setPauseAfterSpec] = useState(false);
  const [enableRefuter, setEnableRefuter] = useState(false);
  const [dependsOnTaskId, setDependsOnTaskId] = useState("");
  const [titleError, setTitleError] = useState<string | null>(null);
  const [repoError, setRepoError] = useState<string | null>(null);

  const resetForm = () => {
    setTitle("");
    setContextBrief("");
    setModelPreset("");
    setRoleOverrides({});
    setPauseAfterSpec(false);
    setEnableRefuter(false);
    setDependsOnTaskId("");
    setTitleError(null);
    setRepoError(null);
    createMutation.reset();
  };

  const handleClose = () => {
    resetForm();
    onClose();
  };

  const effectiveRepo = repoAlias || repos[0]?.alias || "";
  const meta = withRepoWorkflows(metaQuery.data, effectiveRepo);
  const effectiveWorkflow = workflowName || meta?.default_workflow || meta?.workflows[0]?.name || "";

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const cleanTitle = title.trim();
    let invalid = false;

    if (!effectiveRepo) {
      setRepoError("Selecciona un repositorio.");
      invalid = true;
    } else {
      setRepoError(null);
    }

    if (!cleanTitle) {
      setTitleError("El título es obligatorio.");
      invalid = true;
    } else {
      setTitleError(null);
    }

    if (invalid) return;

    const hasOverrides = Object.keys(roleOverrides).length > 0;
    createMutation.mutate(
      {
        repo_alias: effectiveRepo,
        title: cleanTitle,
        context_brief: contextBrief.trim() || null,
        workflow_name: effectiveWorkflow || null,
        model_preset: modelPreset || null,
        role_overrides: hasOverrides ? roleOverrides : null,
        pause_after_spec: pauseAfterSpec,
        ...(enableRefuter ? { enable_refuter: true } : {}),
        depends_on_task_id: dependsOnTaskId.trim() || null,
      },
      {
        onSuccess: (created) => {
          handleClose();
          void navigate(`/tasks/${encodeURIComponent(created.task.task_id)}/thread`);
        },
      },
    );
  };

  return (
    <Sheet
      open={open}
      onClose={handleClose}
      title="Nueva tarea"
      footer={
        <>
          <Button
            variant="ghost"
            size="sm"
            onClick={handleClose}
            disabled={createMutation.isPending}
          >
            Cancelar
          </Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            size="sm"
            busy={createMutation.isPending}
            disabled={metaQuery.isPending}
          >
            Crear tarea
          </Button>
        </>
      }
    >
      <form
        id={formId}
        onSubmit={handleSubmit}
        className="flex flex-col gap-4 px-4 py-4 lg:px-6"
        noValidate
      >
        {createMutation.isError && (
          <p role="alert" className="text-dense text-signal-fail lg:text-meta">
            {errorMessage(createMutation.error)}
          </p>
        )}

        <SelectField
          label="Repositorio"
          value={effectiveRepo}
          error={repoError}
          disabled={createMutation.isPending || repos.length === 0}
          placeholder={repos.length === 0 ? "Sin repositorios" : undefined}
          options={repos.map((repo) => ({ value: repo.alias, label: repo.alias }))}
          onChange={(event) => {
            setRepoAlias(event.target.value);
            setWorkflowName("");
            setModelPreset("");
            setRoleOverrides({});
            setEnableRefuter(false);
            setPauseAfterSpec(false);
            setRepoError(null);
          }}
        />

        <TextField
          label="Título"
          required
          value={title}
          error={titleError}
          disabled={createMutation.isPending}
          placeholder="Ej. Añadir endpoint de exportación CSV"
          onChange={(event) => {
            setTitle(event.target.value);
            if (titleError) setTitleError(null);
          }}
        />

        <TextArea
          label="Contexto"
          rows={3}
          value={contextBrief}
          disabled={createMutation.isPending}
          placeholder="Notas opcionales, alcance o criterios de aceptación…"
          onChange={(event) => setContextBrief(event.target.value)}
        />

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
          disabled={createMutation.isPending}
        />

        <TextField
          label="Depende de tarea (opcional)"
          value={dependsOnTaskId}
          disabled={createMutation.isPending}
          placeholder="task-..."
          onChange={(event) => setDependsOnTaskId(event.target.value)}
        />
      </form>
    </Sheet>
  );
}
