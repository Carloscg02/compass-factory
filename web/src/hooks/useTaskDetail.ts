import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useSyncExternalStore } from "react";
import { ApiError } from "@/api/client";
import {
  askTask,
  continueTask,
  cancelTask,
  createTask,
  feedbackTask,
  getTask,
  getStepRunOutput,
  getTaskDiff,
  getTaskRetryPlan,
  parkTask,
  resolveTask,
  retryTask,
} from "@/api/endpoints";
import { queryKeys } from "@/api/keys";
import type {
  ContinueTaskBody,
  CreateTaskBody,
  FeedbackBody,
  ParkTaskBody,
  ResolveTaskBody,
  RetryTaskBody,
  StepRunOutputResponse,
  TaskDetailResponse,
  TaskDiffResponse,
  TaskRetryDiagnostics,
} from "@/api/types";

export interface AskExchange {
  id: string;
  question: string;
  answer: string;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  cost_usd: number;
  runner: string;
  model: string;
  created_at: string;
}

const EMPTY_ASK_HISTORY: readonly AskExchange[] = [];
const askHistoryStore = new Map<string, readonly AskExchange[]>();
const askListeners = new Map<string, Set<() => void>>();
let askSeq = 0;

function subscribeAskHistory(taskId: string, listener: () => void): () => void {
  let set = askListeners.get(taskId);
  if (!set) {
    set = new Set();
    askListeners.set(taskId, set);
  }
  set.add(listener);
  return () => {
    set.delete(listener);
    if (set.size === 0) {
      askListeners.delete(taskId);
    }
  };
}

function appendAskExchange(taskId: string, exchange: AskExchange): void {
  const prev = askHistoryStore.get(taskId) ?? EMPTY_ASK_HISTORY;
  askHistoryStore.set(taskId, [...prev, exchange]);
  const listeners = askListeners.get(taskId);
  if (listeners) {
    for (const listener of listeners) {
      listener();
    }
  }
}

export function useTaskAskHistory(taskId: string): readonly AskExchange[] {
  const subscribe = useCallback(
    (listener: () => void) => (taskId ? subscribeAskHistory(taskId, listener) : () => {}),
    [taskId],
  );
  const getSnapshot = useCallback(
    () => (taskId ? (askHistoryStore.get(taskId) ?? EMPTY_ASK_HISTORY) : EMPTY_ASK_HISTORY),
    [taskId],
  );
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
}

export function useTask(taskId: string, options?: { enabled?: boolean }) {
  return useQuery<TaskDetailResponse>({
    queryKey: queryKeys.task(taskId),
    queryFn: () => getTask(taskId),
    enabled: Boolean(taskId) && (options?.enabled ?? true),
  });
}

export function useStepRunOutput(taskId: string, stepId: number, enabled: boolean) {
  return useQuery<StepRunOutputResponse>({
    queryKey: queryKeys.stepOutput(taskId, stepId),
    queryFn: () => getStepRunOutput(taskId, stepId),
    enabled: Boolean(taskId) && Number.isFinite(stepId) && enabled,
  });
}

export function useDiff(taskId: string) {
  return useQuery<TaskDiffResponse | null>({
    queryKey: queryKeys.diff(taskId),
    queryFn: async () => {
      try {
        return await getTaskDiff(taskId);
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) {
          return null;
        }
        throw error;
      }
    },
    enabled: Boolean(taskId),
    retry: (count, error) => (error instanceof ApiError && error.status === 404 ? false : count < 2),
  });
}

export function useCreateTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateTaskBody) => createTask(body),
    onSuccess: (created) => {
      queryClient.setQueryData(queryKeys.task(created.task.task_id), created);
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
    },
  });
}

export function useCancelTask(taskId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (reason?: string) => cancelTask(taskId, reason),
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.task(taskId), updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.task(taskId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.metricsRoot });
    },
  });
}

export function useFeedbackTask(taskId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: FeedbackBody) => feedbackTask(taskId, body),
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.task(taskId), updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.task(taskId) });
    },
  });
}

export function useTaskRetryPlan(taskId: string, enabled: boolean) {
  return useQuery<TaskRetryDiagnostics>({
    queryKey: queryKeys.retryPlan(taskId),
    queryFn: () => getTaskRetryPlan(taskId),
    enabled: Boolean(taskId) && enabled,
  });
}

export function useRetryTask(taskId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: RetryTaskBody) => retryTask(taskId, body),
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.task(taskId), updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.task(taskId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.retryPlan(taskId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.metricsRoot });
    },
  });
}

export function useContinueTask(taskId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body?: ContinueTaskBody) => continueTask(taskId, body),
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.task(taskId), updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.task(taskId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.retryPlan(taskId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.metricsRoot });
    },
  });
}

export function useParkTask(taskId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body?: ParkTaskBody) => parkTask(taskId, body),
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.task(taskId), updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.task(taskId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.retryPlan(taskId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
    },
  });
}

export function useResolveTask(taskId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ResolveTaskBody) => resolveTask(taskId, body),
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.task(taskId), updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.task(taskId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.retryPlan(taskId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.metricsRoot });
    },
  });
}

export function useAskTask(taskId: string) {
  return useMutation({
    mutationFn: (question: string) => askTask(taskId, question),
    onSuccess: (response, question) => {
      askSeq += 1;
      appendAskExchange(taskId, {
        id: `ask-${taskId}-${askSeq}`,
        question,
        answer: response.answer,
        input_tokens: response.input_tokens,
        output_tokens: response.output_tokens,
        cached_tokens: response.cached_tokens,
        cost_usd: response.cost_usd,
        runner: response.runner,
        model: response.model,
        created_at: new Date().toISOString(),
      });
    },
  });
}
