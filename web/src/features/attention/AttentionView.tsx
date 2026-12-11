import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Plus } from "lucide-react";
import { queryKeys } from "@/api/keys";
import { useMeta, resolveRepoAlias } from "@/hooks/useMeta";
import {
  useAttentionTasks,
  useRecentTasks,
  useRunningTasks,
  type RecentFilter,
} from "@/hooks/useTasks";
import { ViewHeader } from "@/shell/AppShell";
import { Button } from "@/ui/Button";
import { RowList, Section } from "@/ui/Layout";
import { Segmented, type SegmentedOption } from "@/ui/Segmented";
import { EmptyState, QueryState, SkeletonRows } from "@/ui/States";
import { NewTaskSheet } from "@/features/task/NewTaskSheet";
import { AttentionBlock } from "./AttentionBlock";
import { LiveRunRow } from "./LiveRunRow";
import { TaskRow } from "./TaskRow";

const RECENT_OPTIONS: readonly SegmentedOption<RecentFilter>[] = [
  { value: "all", label: "Todas" },
  { value: "active", label: "Activas" },
  { value: "done", label: "Completadas" },
  { value: "failed", label: "Fallidas" },
];

export function AttentionView({
  renderNewTaskSheet,
}: {
  renderNewTaskSheet?: (props: { open: boolean; onClose: () => void }) => React.ReactNode;
}) {
  const [recentFilter, setRecentFilter] = useState<RecentFilter>("all");
  const [repoFilter, setRepoFilter] = useState("");
  const [newTaskOpen, setNewTaskOpen] = useState(false);

  const queryClient = useQueryClient();
  const metaQuery = useMeta();
  const attentionQuery = useAttentionTasks();
  const runningQuery = useRunningTasks();
  const recentQuery = useRecentTasks(recentFilter, repoFilter);

  const retryAllTasks = () => {
    void queryClient.refetchQueries({ queryKey: queryKeys.tasksRoot });
  };

  const meta = metaQuery.data;
  const repos = meta?.repos ?? [];

  return (
    <>
      <ViewHeader
        title="Atención"
        actions={
          <Button variant="secondary" size="sm" onClick={() => setNewTaskOpen(true)}>
            <Plus aria-hidden="true" className="size-4" strokeWidth={1.5} />
            Nueva
          </Button>
        }
      />

      <Section
        id="attention-urgent"
        title="Requiere tu atención"
        count={attentionQuery.data?.length}
        tone="attention"
      >
        <QueryState
          query={attentionQuery}
          isEmpty={(items) => items.length === 0}
          loading={<SkeletonRows count={2} label="Cargando decisiones pendientes" />}
          empty={
            <EmptyState
              compact
              title="Nada requiere tu atención"
              description="Las decisiones ADR y aprobaciones aparecerán aquí."
            />
          }
          errorTitle="No se pudieron cargar las acciones pendientes"
          onRetry={retryAllTasks}
        >
          {(items) =>
            items.map((task) => (
              <AttentionBlock
                key={task.task_id}
                task={task}
                repoLabel={resolveRepoAlias(task.repo_path, repos)}
                showHeaderLink
              />
            ))
          }
        </QueryState>
      </Section>

      <Section
        id="attention-running"
        title="En curso"
        count={runningQuery.data?.length}
        tone="running"
      >
        <QueryState
          query={runningQuery}
          isEmpty={(items) => items.length === 0}
          loading={<SkeletonRows count={1} label="Cargando tareas en curso" />}
          empty={
            <EmptyState
              compact
              title="Sin tareas en ejecución"
              description="Cuando la fábrica ejecute una tarea verás su progreso aquí."
            />
          }
          errorTitle="No se pudieron cargar las tareas en curso"
          onRetry={retryAllTasks}
        >
          {(items) => (
            <RowList label="Tareas en curso">
              {items.map((task) => (
                <LiveRunRow key={task.task_id} task={task} meta={meta} />
              ))}
            </RowList>
          )}
        </QueryState>
      </Section>

      <Section
        id="attention-recent"
        title="Recientes"
        count={recentQuery.data?.length}
        action={
          <div className="flex flex-wrap items-center gap-2">
            <Segmented
              label="Filtrar por estado"
              size="sm"
              value={recentFilter}
              onChange={setRecentFilter}
              options={RECENT_OPTIONS}
            />
            <select
              aria-label="Filtrar por repositorio"
              value={repoFilter}
              onChange={(event) => setRepoFilter(event.target.value)}
              className="min-h-9 rounded-control border border-border-strong bg-surface-subtle px-2.5 text-meta text-text-primary lg:min-h-7"
            >
              <option value="">Todos los repos</option>
              {repos.map((repo) => (
                <option key={repo.alias} value={repo.alias}>
                  {repo.alias}
                </option>
              ))}
            </select>
          </div>
        }
      >
        <QueryState
          query={recentQuery}
          isEmpty={(items) => items.length === 0}
          loading={<SkeletonRows count={3} label="Cargando tareas recientes" />}
          empty={
            <EmptyState
              title="No hay tareas que coincidan"
              description="Prueba a cambiar los filtros o crea una nueva tarea."
            />
          }
          errorTitle="No se pudieron cargar las tareas recientes"
          onRetry={retryAllTasks}
        >
          {(items) => (
            <RowList label="Tareas recientes">
              {items.map((task) => (
                <TaskRow
                  key={task.task_id}
                  task={task}
                  repoLabel={resolveRepoAlias(task.repo_path, repos)}
                />
              ))}
            </RowList>
          )}
        </QueryState>
      </Section>

      {renderNewTaskSheet ? (
        renderNewTaskSheet({ open: newTaskOpen, onClose: () => setNewTaskOpen(false) })
      ) : (
        <NewTaskSheet open={newTaskOpen} onClose={() => setNewTaskOpen(false)} />
      )}
    </>
  );
}
