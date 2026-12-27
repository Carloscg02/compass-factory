import { useState } from "react";
import { ArrowLeft } from "lucide-react";
import { NavLink, Outlet, useLocation, useOutletContext, useParams } from "react-router";
import type { MetaResponse, TaskDetailResponse } from "@/api/types";
import { TERMINAL_STATUSES } from "@/domain/status";
import { withRepoWorkflows } from "@/features/factory/workflowRoles";
import { resolveRepoAlias, useMeta } from "@/hooks/useMeta";
import { useCancelTask, useTask } from "@/hooks/useTaskDetail";
import { ViewHeader } from "@/shell/AppShell";
import { Button, ButtonLink } from "@/ui/Button";
import { cn } from "@/ui/cn";
import { TextField } from "@/ui/Field";
import { Sheet } from "@/ui/Sheet";
import { errorMessage, ErrorState, SkeletonRows } from "@/ui/States";
import { TaskHeader } from "./TaskHeader";

export interface TaskDetailOutletContext {
  detail: TaskDetailResponse;
  meta?: MetaResponse;
}

export function useTaskDetailContext(): TaskDetailOutletContext {
  return useOutletContext<TaskDetailOutletContext>();
}

const SUBTABS = [
  { id: "thread", label: "Hilo" },
  { id: "diff", label: "Diff" },
  { id: "evidence", label: "Evidencias" },
] as const;

function CancelTaskSheet({
  taskId,
  taskTitle,
  open,
  onClose,
}: {
  taskId: string;
  taskTitle: string;
  open: boolean;
  onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  const cancelMutation = useCancelTask(taskId);

  const handleClose = () => {
    setReason("");
    cancelMutation.reset();
    onClose();
  };

  const confirmCancel = () => {
    cancelMutation.mutate(reason.trim() || undefined, {
      onSuccess: () => {
        handleClose();
      },
    });
  };

  return (
    <Sheet
      open={open}
      onClose={handleClose}
      title="Cancelar tarea"
      description={taskTitle}
      footer={
        <>
          <Button
            variant="ghost"
            size="sm"
            onClick={handleClose}
            disabled={cancelMutation.isPending}
          >
            Volver
          </Button>
          <Button
            variant="danger"
            size="sm"
            busy={cancelMutation.isPending}
            onClick={confirmCancel}
          >
            Confirmar cancelación
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-3 px-4 py-4 lg:px-6">
        <p className="text-dense text-text-secondary">
          La ejecución se detendrá y la tarea pasará a estado cancelado.
        </p>
        {cancelMutation.isError && (
          <p role="alert" className="text-meta text-signal-fail">
            {errorMessage(cancelMutation.error)}
          </p>
        )}
        <TextField
          label="Motivo (opcional)"
          value={reason}
          disabled={cancelMutation.isPending}
          placeholder="Ej. Cambio de prioridad"
          onChange={(event) => setReason(event.target.value)}
        />
      </div>
    </Sheet>
  );
}

/**
 * Focused task detail shell rendered outside `AppShell` (no bottom TabBar).
 * Hosts `ViewHeader` with Back button, `TaskHeader`, subtab navigation, and
 * nested subtab `<Outlet />`.
 */
export function TaskDetailLayout() {
  const { taskId = "" } = useParams<{ taskId: string }>();
  const location = useLocation();
  const [cancelOpen, setCancelOpen] = useState(false);

  const taskQuery = useTask(taskId);
  const metaQuery = useMeta();

  const detail = taskQuery.data;
  const task = detail?.task;
  const meta = withRepoWorkflows(
    metaQuery.data,
    resolveRepoAlias(task?.repo_path ?? "", metaQuery.data?.repos),
  );
  const canCancel = Boolean(task && !TERMINAL_STATUSES.has(task.status));
  const encodedId = encodeURIComponent(taskId);

  return (
    <div className="flex min-h-dvh w-full min-w-0 flex-col bg-surface pl-safe pr-safe">
      <div className="mx-auto flex min-h-dvh w-full max-w-wide min-w-0 flex-1 flex-col lg:border-x lg:border-border-subtle">
        <ViewHeader
          leading={
            <ButtonLink to="/" variant="ghost" size="sm" aria-label="Volver a Atención">
              <ArrowLeft aria-hidden="true" className="size-4" strokeWidth={1.5} />
              Atrás
            </ButtonLink>
          }
          title={task?.title ?? "Detalle de tarea"}
          displayTitle={false}
          actions={
            canCancel ? (
              <Button variant="danger" size="sm" onClick={() => setCancelOpen(true)}>
                Cancelar
              </Button>
            ) : undefined
          }
        />

        {taskQuery.isPending ? (
          <main className="min-w-0 flex-1">
            <SkeletonRows count={4} label="Cargando detalle de tarea" />
          </main>
        ) : taskQuery.isError || !detail ? (
          <main className="min-w-0 flex-1">
            <ErrorState
              title="No se pudo cargar la tarea"
              error={taskQuery.error}
              onRetry={() => void taskQuery.refetch()}
            />
          </main>
        ) : (
          <main className="flex min-w-0 flex-1 flex-col">
            <TaskHeader task={detail.task} stepRuns={detail.step_runs} meta={meta} />

            <div
              role="tablist"
              aria-label="Secciones de la tarea"
              className="flex min-w-0 border-b border-border-subtle bg-surface px-4 lg:px-6"
            >
              {SUBTABS.map((tab) => {
                const to = `/tasks/${encodedId}/${tab.id}`;
                const active = location.pathname.endsWith(`/${tab.id}`);
                return (
                  <NavLink
                    key={tab.id}
                    to={to}
                    role="tab"
                    aria-selected={active}
                    className={cn(
                      "inline-flex min-h-touch items-center border-b-2 px-3 text-dense transition-colors duration-150 ease-kb lg:min-h-10",
                      active
                        ? "border-accent-primary font-medium text-text-primary"
                        : "border-transparent text-text-muted hover:text-text-primary",
                    )}
                  >
                    {tab.label}
                  </NavLink>
                );
              })}
            </div>

            <div className="flex min-w-0 flex-1 flex-col">
              <Outlet
                context={{ detail, meta } satisfies TaskDetailOutletContext}
              />
            </div>
          </main>
        )}
      </div>

      {task && (
        <CancelTaskSheet
          taskId={task.task_id}
          taskTitle={task.title}
          open={cancelOpen}
          onClose={() => setCancelOpen(false)}
        />
      )}
    </div>
  );
}
