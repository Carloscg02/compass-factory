import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createBacklogItem,
  deleteBacklogItem,
  discussBacklogItem,
  getBacklogItem,
  importBacklogMarkdown,
  launchBacklogItem,
  listBacklogItems,
  updateBacklogItem,
} from "@/api/endpoints";
import { queryKeys } from "@/api/keys";
import type {
  BacklogDetailResponse,
  BacklogListFilters,
  CreateBacklogItemBody,
  ImportBacklogBody,
  LaunchBacklogBody,
  UpdateBacklogItemBody,
} from "@/api/types";

export function useBacklogItems(filters?: BacklogListFilters) {
  return useQuery({
    queryKey: queryKeys.backlogList(filters),
    queryFn: () => listBacklogItems(filters),
    select: (data) => data.items,
  });
}

export function useBacklogItem(itemId?: string) {
  return useQuery({
    queryKey: queryKeys.backlogItem(itemId ?? ""),
    queryFn: () => getBacklogItem(itemId!),
    enabled: Boolean(itemId),
  });
}

export function useCreateBacklogItem() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateBacklogItemBody) => createBacklogItem(body),
    onSuccess: (res) => {
      queryClient.setQueryData<BacklogDetailResponse>(
        queryKeys.backlogItem(res.item.item_id),
        res,
      );
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
    },
  });
}

export function useUpdateBacklogItem() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ itemId, body }: { itemId: string; body: UpdateBacklogItemBody }) =>
      updateBacklogItem(itemId, body),
    onSuccess: (res) => {
      queryClient.setQueryData<BacklogDetailResponse>(
        queryKeys.backlogItem(res.item.item_id),
        res,
      );
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
    },
  });
}

export function useDeleteBacklogItem() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (itemId: string) => deleteBacklogItem(itemId),
    onSuccess: (_res, itemId) => {
      queryClient.removeQueries({ queryKey: queryKeys.backlogItem(itemId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
    },
  });
}

export function useDiscussBacklogItem() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ itemId, chatId }: { itemId: string; chatId?: number }) =>
      discussBacklogItem(itemId, chatId !== undefined ? { chat_id: chatId } : undefined),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogItem(res.item.item_id) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.discoveryRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.discovery(res.session.session_id) });
    },
  });
}

export function useLaunchBacklogItem() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ itemId, body }: { itemId: string; body?: LaunchBacklogBody }) =>
      launchBacklogItem(itemId, body),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogItem(res.item.item_id) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
    },
  });
}

export function useImportBacklogMarkdown() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ImportBacklogBody) => importBacklogMarkdown(body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
    },
  });
}
