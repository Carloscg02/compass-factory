import { useEffect, useState, type KeyboardEvent } from "react";
import { useSearchParams } from "react-router";
import { ApiError } from "@/api/client";
import type { MetaResponse, TaskRecord } from "@/api/types";
import { getWorkflowStages } from "@/hooks/useMeta";
import { useAskTask, useFeedbackTask } from "@/hooks/useTaskDetail";
import { Button } from "@/ui/Button";
import { SelectField } from "@/ui/Field";
import { Segmented, type SegmentedOption } from "@/ui/Segmented";
import { errorMessage } from "@/ui/States";

export type ComposerMode = "ask" | "feedback";

const MODE_OPTIONS: readonly SegmentedOption<ComposerMode>[] = [
  { value: "ask", label: "Preguntar" },
  { value: "feedback", label: "Pedir cambios" },
];

function useVisualViewportInset(): number {
  const [inset, setInset] = useState(0);

  useEffect(() => {
    const vv = window.visualViewport;
    if (!vv) return;

    const update = () => {
      const next = Math.max(0, Math.round(window.innerHeight - (vv.height + vv.offsetTop)));
      setInset(next);
    };

    update();
    vv.addEventListener("resize", update);
    vv.addEventListener("scroll", update);
    return () => {
      vv.removeEventListener("resize", update);
      vv.removeEventListener("scroll", update);
    };
  }, []);

  return inset;
}

/**
 * Sticky bottom dual composer for read-only `/ask` queries and `/feedback`
 * stage re-runs. Disabled with a discreet notice while the task is running or queued.
 */
export function DualComposer({
  task,
  meta,
}: {
  task: TaskRecord;
  meta?: MetaResponse;
}) {
  const [searchParams] = useSearchParams();
  const composeParam = searchParams.get("compose");
  const [modeSelection, setModeSelection] = useState<{
    param: string | null;
    mode: ComposerMode;
  } | null>(null);
  const mode: ComposerMode =
    modeSelection && modeSelection.param === composeParam
      ? modeSelection.mode
      : composeParam === "feedback"
        ? "feedback"
        : "ask";

  const [draft, setDraft] = useState("");
  const [selectedStage, setSelectedStage] = useState<string | null>(null);
  const [conflictError, setConflictError] = useState<string | null>(null);

  const askMutation = useAskTask(task.task_id);
  const feedbackMutation = useFeedbackTask(task.task_id);
  const keyboardInset = useVisualViewportInset();

  if (task.status === "RUNNING" || task.status === "QUEUED") {
    return (
      <div
        style={keyboardInset > 0 ? { paddingBottom: `${keyboardInset}px` } : undefined}
        className="sticky bottom-0 z-20 border-t border-border-subtle bg-surface pb-safe"
      >
        <p className="px-4 py-3 text-meta text-text-muted lg:px-6">
          El compositor se activa cuando la tarea se detenga
        </p>
      </div>
    );
  }

  const stages = getWorkflowStages(task.workflow_name, meta);
  const defaultStage =
    stages.find((stage) => stage.id === task.current_stage)?.id ?? stages[0]?.id ?? "";
  const effectiveStage = selectedStage ?? defaultStage;

  const activeMutation = mode === "ask" ? askMutation : feedbackMutation;
  const isPending = activeMutation.isPending;

  const submit = () => {
    const trimmed = draft.trim();
    if (!trimmed || isPending) return;
    setConflictError(null);

    if (mode === "ask") {
      askMutation.mutate(trimmed, {
        onSuccess: () => {
          setDraft("");
          setConflictError(null);
        },
        onError: (err) => {
          if (err instanceof ApiError && err.status === 409) {
            setConflictError("La tarea está en ejecución; vuelve a intentarlo cuando se detenga");
          }
        },
      });
      return;
    }

    feedbackMutation.mutate(
      {
        message: trimmed,
        target_stage: effectiveStage || null,
      },
      {
        onSuccess: () => {
          setDraft("");
          setConflictError(null);
        },
      },
    );
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  };

  const handleModeChange = (nextMode: ComposerMode) => {
    setModeSelection({ param: composeParam, mode: nextMode });
    setConflictError(null);
    askMutation.reset();
    feedbackMutation.reset();
  };

  const alertText =
    conflictError ?? (activeMutation.isError ? errorMessage(activeMutation.error) : null);

  return (
    <div
      style={keyboardInset > 0 ? { paddingBottom: `${keyboardInset}px` } : undefined}
      className="sticky bottom-0 z-20 border-t border-border-subtle bg-surface pb-safe"
    >
      <div className="flex min-w-0 flex-col gap-2.5 px-4 py-3 lg:px-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Segmented
            label="Modo del compositor"
            size="sm"
            value={mode}
            onChange={handleModeChange}
            options={MODE_OPTIONS}
          />
          {mode === "feedback" && (
            <div className="min-w-0 flex-1 sm:max-w-56">
              <SelectField
                label="Etapa destino"
                value={effectiveStage}
                disabled={isPending}
                placeholder={stages.length === 0 ? "Auto (etapa actual)" : undefined}
                options={stages.map((stage) => ({
                  value: stage.id,
                  label: stage.role ? `${stage.id} (${stage.role})` : stage.id,
                }))}
                onChange={(event) => setSelectedStage(event.target.value)}
              />
            </div>
          )}
        </div>

        {alertText && (
          <p role="alert" className="text-meta text-signal-fail">
            {alertText}
          </p>
        )}

        <div className="flex min-w-0 items-end gap-2">
          <textarea
            aria-label={mode === "ask" ? "Pregunta sobre la tarea" : "Instrucciones de cambio"}
            rows={2}
            value={draft}
            disabled={isPending}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={
              mode === "ask"
                ? "Pregunta sin modificar la tarea…"
                : "Describe los cambios para reanudar la tarea…"
            }
            className="min-h-touch min-w-0 flex-1 resize-y rounded-control border border-border-strong bg-surface-subtle px-3 py-2 text-body text-text-primary placeholder:text-text-muted transition-colors duration-150 ease-kb hover:border-text-muted focus:border-accent-primary focus:outline-none disabled:opacity-50 lg:text-dense"
          />
          <Button
            variant="primary"
            size="md"
            disabled={!draft.trim()}
            busy={isPending}
            onClick={submit}
          >
            Enviar
          </Button>
        </div>
      </div>
    </div>
  );
}
