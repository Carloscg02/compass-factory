import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  applyDiscoverySplit,
  confirmDiscoverySession,
  createDiscoverySession,
  discardDiscoverySession,
  getDiscoverySession,
  listDiscoverySessions,
  postDiscoveryMessage,
  saveDiscoveryToBacklog,
} from "@/api/endpoints";
import { queryKeys } from "@/api/keys";
import type {
  ApplyDiscoverySplitBody,
  CreateDiscoveryBody,
  DiscoveryConfirmBody,
  DiscoverySessionFilters,
  DiscoverySessionResponse,
  SaveDiscoveryToBacklogBody,
} from "@/api/types";

export function useDiscoverySessions(filters?: DiscoverySessionFilters) {
  return useQuery({
    queryKey: queryKeys.discoveryList(filters),
    queryFn: () => listDiscoverySessions(filters),
    select: (data) => data.sessions,
  });
}

export function useDiscoverySession(sessionId?: string) {
  return useQuery({
    queryKey: queryKeys.discovery(sessionId ?? ""),
    queryFn: () => getDiscoverySession(sessionId!),
    select: (data) => data.session,
    enabled: Boolean(sessionId),
  });
}

export function useCreateDiscoverySession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateDiscoveryBody) => createDiscoverySession(body),
    onSuccess: (res) => {
      queryClient.setQueryData<DiscoverySessionResponse>(
        queryKeys.discovery(res.session.session_id),
        { session: res.session },
      );
      void queryClient.invalidateQueries({ queryKey: queryKeys.discoveryRoot });
    },
  });
}

export function useSendDiscoveryMessage(sessionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (message: string) => postDiscoveryMessage(sessionId, message),
    onSuccess: (res) => {
      queryClient.setQueryData<DiscoverySessionResponse>(
        queryKeys.discovery(sessionId),
        { session: res.session },
      );
      void queryClient.invalidateQueries({ queryKey: queryKeys.discoveryRoot });
    },
  });
}

export function useConfirmDiscoverySession(sessionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: DiscoveryConfirmBody) => confirmDiscoverySession(sessionId, body),
    onSuccess: (res) => {
      queryClient.setQueryData<DiscoverySessionResponse>(
        queryKeys.discovery(sessionId),
        { session: res.session },
      );
      void queryClient.invalidateQueries({ queryKey: queryKeys.discoveryRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.discovery(sessionId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
    },
  });
}

export function useDiscardDiscoverySession(sessionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => discardDiscoverySession(sessionId),
    onSuccess: (res) => {
      queryClient.setQueryData<DiscoverySessionResponse>(
        queryKeys.discovery(sessionId),
        { session: res.session },
      );
      void queryClient.invalidateQueries({ queryKey: queryKeys.discoveryRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.discovery(sessionId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
    },
  });
}

export function useSaveDiscoveryToBacklog(sessionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body?: SaveDiscoveryToBacklogBody) => saveDiscoveryToBacklog(sessionId, body),
    onSuccess: (res) => {
      queryClient.setQueryData<DiscoverySessionResponse>(
        queryKeys.discovery(sessionId),
        { session: res.session },
      );
      void queryClient.invalidateQueries({ queryKey: queryKeys.discoveryRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.discovery(sessionId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogItem(res.item.item_id) });
    },
  });
}

export function useApplyDiscoverySplit(sessionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body?: ApplyDiscoverySplitBody) => applyDiscoverySplit(sessionId, body),
    onSuccess: (res) => {
      if (res.session) {
        queryClient.setQueryData<DiscoverySessionResponse>(
          queryKeys.discovery(sessionId),
          { session: res.session },
        );
      }
      void queryClient.invalidateQueries({ queryKey: queryKeys.discoveryRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.discovery(sessionId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogItem(res.phase.item_id) });
    },
  });
}
