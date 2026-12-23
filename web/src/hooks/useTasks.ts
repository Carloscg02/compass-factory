import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { approveTask, decideTask, listTasks } from "@/api/endpoints";
import { queryKeys } from "@/api/keys";
import type { TaskListFilters, TaskRecord } from "@/api/types";
import { TERMINAL_STATUSES } from "@/domain/status";

export type RecentFilter = "all" | "active" | "done" | "failed";

export function useTasks(filters?: TaskListFilters, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: queryKeys.tasks(filters),
    queryFn: () => listTasks(filters),
    select: (data) => data.tasks,
    enabled: options?.enabled ?? true,
  });
}

export function useAttentionTasks() {
  return useQuery({
    queryKey: queryKeys.tasks({ status: "AWAITING_APPROVAL", limit: 100 }),
    queryFn: () => listTasks({ status: "AWAITING_APPROVAL", limit: 100 }),
    select: (data): TaskRecord[] =>
      data.tasks.filter((t) => t.status === "AWAITING_APPROVAL" || t.pending_decision !== null),
  });
}

export function useRunningTasks() {
  return useQuery({
    queryKey: queryKeys.tasks({ status: "RUNNING", limit: 100 }),
    queryFn: () => listTasks({ status: "RUNNING", limit: 100 }),
    select: (data): TaskRecord[] => data.tasks.filter((t) => t.status === "RUNNING"),
  });
}

export function useRecentTasks(filter: RecentFilter, repoAlias: string) {
  const apiFilters: TaskListFilters = {
    status: filter === "done" ? "COMPLETED" : filter === "failed" ? "FAILED" : undefined,
    repo: repoAlias || undefined,
    limit: 100,
  };
  return useQuery({
    queryKey: queryKeys.tasks(apiFilters),
    queryFn: () => listTasks(apiFilters),
    select: (data): TaskRecord[] => {
      if (filter === "active") {
        return data.tasks.filter((t) => !TERMINAL_STATUSES.has(t.status));
      }
      return data.tasks;
    },
  });
}

export function useApproveTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      taskId,
      note,
      merge,
      expectedRevision,
      expectedPrUrl,
    }: {
      taskId: string;
      note?: string;
      merge?: boolean;
      expectedRevision?: string;
      expectedPrUrl?: string;
    }) => approveTask(taskId, note, merge, expectedRevision, expectedPrUrl),
    onSuccess: (_data, { taskId }) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.task(taskId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.metricsRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
    },
  });
}

export function useDecideTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ taskId, option }: { taskId: string; option: number }) =>
      decideTask(taskId, option),
    onSuccess: (_data, { taskId }) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.task(taskId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.metricsRoot });
    },
  });
}
