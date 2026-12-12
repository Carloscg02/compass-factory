import { useId, useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import type { MetaResponse, RoleRouting } from "@/api/types";
import { useConfirmDiscoverySession } from "@/hooks/useDiscovery";
import { Button } from "@/ui/Button";
import { Sheet } from "@/ui/Sheet";
import { errorMessage } from "@/ui/States";
import { LaunchConfigFields } from "./LaunchConfigFields";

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
          disabled={confirmMutation.isPending}
        />

        {submitError && (
          <p role="alert" className="text-meta text-signal-fail">
            {submitError}
          </p>
        )}
      </form>
    </Sheet>
  );
}
