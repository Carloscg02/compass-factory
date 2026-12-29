import { useState } from "react";
import { useNavigate } from "react-router";
import type { MetaResponse, RoleRouting } from "@/api/types";
import { LaunchActions, LaunchError, OrderContractView } from "@/features/contract/OrderContractView";
import { useOrderContract } from "@/features/contract/useOrderContract";
import { useConfirmDiscoverySession } from "@/hooks/useDiscovery";
import { Disclosure } from "@/ui/Disclosure";
import { Sheet } from "@/ui/Sheet";
import { LaunchConfigFields } from "./LaunchConfigFields";

type LaunchFormProps = { onClose: () => void; sessionId: string; meta?: MetaResponse };

function LaunchForm({ onClose, sessionId, meta }: LaunchFormProps) {
  const navigate = useNavigate();
  const confirmMutation = useConfirmDiscoverySession(sessionId);
  const contract = useOrderContract({ session_id: sessionId });

  const workflows = meta?.workflows ?? [];
  const defaultWorkflow = meta?.default_workflow || workflows[0]?.name || "";

  const [workflowName, setWorkflowName] = useState("");
  const [modelPreset, setModelPreset] = useState("");
  const [roleOverrides, setRoleOverrides] = useState<Record<string, RoleRouting>>({});
  const [pauseAfterSpec, setPauseAfterSpec] = useState(false);
  const [enableRefuter, setEnableRefuter] = useState(false);
  const [optionsOpen, setOptionsOpen] = useState(false);
  const [submitError, setSubmitError] = useState<unknown>(null);
  const [submitting, setSubmitting] = useState<"confirm" | "assisted" | null>(null);
  const busy = submitting !== null;

  async function launch(confirm: boolean) {
    setSubmitError(null);
    setSubmitting(confirm ? "confirm" : "assisted");
    const hasOverrides = Object.keys(roleOverrides).length > 0;
    try {
      const { submission, gaps } = await contract.prepare(confirm);
      if (gaps.length > 0 && !contract.needsAssistance) return;
      const res = await confirmMutation.mutateAsync({
        workflow_name: workflowName || defaultWorkflow || null,
        model_preset: modelPreset || null,
        role_overrides: hasOverrides ? roleOverrides : null,
        pause_after_spec: pauseAfterSpec,
        ...(enableRefuter ? { enable_refuter: true } : {}),
        contract: submission,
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

export function LaunchSheet({ open, ...form }: LaunchFormProps & { open: boolean }) {
  return (
    <Sheet
      open={open}
      onClose={form.onClose}
      title="Lanzar a fábrica"
      description="Revisa lo acordado antes de empezar."
    >
      {open && <LaunchForm {...form} />}
    </Sheet>
  );
}
