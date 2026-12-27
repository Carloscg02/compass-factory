import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ApiError, request } from "@/api/client";
import type {
  Card,
  ChatAccount,
  ChatBudget,
  ChatChanges,
  ChatChoice,
  ChatItem,
  ChatMeta,
  ChatPage,
  ChatSchedule,
  ChatThread,
  DraftMode,
  FoundThread,
  NewChatThread,
  SavedDraft,
} from "./types";

function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: "POST", body: JSON.stringify(body) });
}

const thread = (id: string) => `/chat/threads/${encodeURIComponent(id)}`;

const ofCard = (itemId: string) => `/chat/cards/${encodeURIComponent(itemId)}/threads`;
const ofTask = (taskId: string) => `/chat/tasks/${encodeURIComponent(taskId)}/threads`;

/** The agent is told what is going on with the hours this person sees. */
const ask = <T>(path: string, body: object) =>
  post<T>(path, { ...body, time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone });

export const chatApi = {
  create: (body: NewChatThread) => ask<ChatThread>("/chat/threads", body),
  discuss: (itemId: string, body: Omit<NewChatThread, "repo">) => ask<ChatThread>(ofCard(itemId), body),
  discussTask: (taskId: string, body: Omit<NewChatThread, "repo">) => ask<ChatThread>(ofTask(taskId), body),
  propose: (id: string, clientId: string, mode: DraftMode) =>
    post<ChatItem>(`${thread(id)}/drafts`, { client_id: clientId, mode }),
  save: (id: string, draftId: string, body: Card & { parent_id?: string | null; base_rev?: string }) =>
    post<SavedDraft>(`${thread(id)}/drafts/${encodeURIComponent(draftId)}/save`, body),
  page: (id: string, before?: number) =>
    request<ChatPage>(`${thread(id)}${before === undefined ? "" : `?before=${before}`}`),
  send: (id: string, clientId: string, text: string, images: string[]) =>
    ask<ChatItem>(`${thread(id)}/messages`, { client_id: clientId, text, images }),
  upload: (image: Blob) =>
    request<{ id: string }>("/chat/images", {
      method: "POST",
      body: image,
      headers: { "Content-Type": image.type },
    }),
  imageUrl: (id: string) => `/api/chat/images/${id}`,
  rename: (id: string, title: string) =>
    request<ChatThread>(thread(id), { method: "PATCH", body: JSON.stringify({ title }) }),
  choose: (id: string, options: Record<string, string>) =>
    request<ChatThread>(thread(id), { method: "PATCH", body: JSON.stringify({ options }) }),
  letWork: (id: string) =>
    request<ChatThread>(thread(id), { method: "PATCH", body: JSON.stringify({ works: true }) }),
  repeat: (id: string, schedule: Omit<ChatSchedule, "next_at">) =>
    post<ChatThread>(`${thread(id)}/schedule`, schedule),
  doNow: (id: string, clientId: string) => ask<ChatItem>(`${thread(id)}/now`, { client_id: clientId }),
  repeatNoMore: (id: string) => request<ChatThread>(`${thread(id)}/schedule`, { method: "DELETE" }),
  deliver: (id: string, mark: string, title: string) =>
    post<{ url: string }>(`${thread(id)}/deliver`, { mark, title }),
  discard: (id: string) => request<ChatThread>(`${thread(id)}/work`, { method: "DELETE" }),
  remove: (id: string) => request<void>(thread(id), { method: "DELETE" }),
  seen: (id: string) => post<void>(`${thread(id)}/seen`, {}),
  cancel: (id: string) => post<unknown>(`${thread(id)}/cancel`, {}),
  device: (endpoint: string, wanted: { enabled: boolean; test?: boolean }) =>
    post<void>("/chat/devices", { endpoint, contact: window.location.origin, ...wanted }),
  connect: (name: string) => post<ChatAccount[]>(`/chat/accounts/${name}/login`, {}),
  connectCode: (name: string, code: string) => post<ChatAccount[]>(`/chat/accounts/${name}/code`, { code }),
  connectStop: (name: string) => post<ChatAccount[]>(`/chat/accounts/${name}/stop`, {}),
  disconnect: (name: string) => request<ChatAccount[]>(`/chat/accounts/${name}`, { method: "DELETE" }),
  eventsUrl: (id: string) => `/api${thread(id)}/events`,
};

export const chatKeys = {
  status: ["chat", "status"] as const,
  meta: ["chat", "meta"] as const,
  budget: ["chat", "budget"] as const,
  accounts: ["chat", "accounts"] as const,
  choices: ["chat", "choices"] as const,
  threads: ["chat", "threads"] as const,
  changes: (id: string) => ["chat", "changes", id] as const,
  notices: (key: string) => ["chat", "notices", key] as const,
  search: (text: string) => ["chat", "threads", "search", text] as const,
  ofCard: (itemId: string) => ["chat", "threads", "card", itemId] as const,
  ofTask: (taskId: string) => ["chat", "threads", "task", taskId] as const,
};

/** Whether this server has the chat configured. `undefined` until it is known. */
export function useChatEnabled(): boolean | undefined {
  const { data } = useQuery({
    queryKey: chatKeys.status,
    queryFn: () => request<{ enabled: boolean }>("/chat/status"),
    staleTime: Infinity,
  });
  return data?.enabled;
}

export function useChatMeta() {
  return useQuery({
    queryKey: chatKeys.meta,
    queryFn: () => request<ChatMeta>("/chat/meta"),
    staleTime: 60_000,
  });
}

/** The agents that can be connected. An older service has none, and that is not worth telling. */
export function useChatAccounts(watching: boolean) {
  return useQuery({
    queryKey: chatKeys.accounts,
    queryFn: () => request<ChatAccount[]>("/chat/accounts"),
    retry: false,
    refetchOnWindowFocus: "always",
    refetchInterval: ({ state }) =>
      watching && state.data?.some(({ attempt }) => attempt && !["done", "failed"].includes(attempt.state)) ? 1500 : false,
  });
}

/**
 * The models of an agent, and the efforts of the one that is chosen: each model has its own.
 * An older service does not say, and then there is nothing to choose.
 */
export function useChatChoices(agent: string, model = "") {
  const ask = (of: string) => ({
    queryKey: [...chatKeys.choices, agent, of],
    queryFn: () =>
      request<ChatChoice[]>(
        `/chat/agents/${encodeURIComponent(agent)}/choices${of && `?model=${encodeURIComponent(of)}`}`,
      ),
    retry: false,
    staleTime: 10 * 60_000,
  });
  const first = useQuery(ask(""));
  const known = first.data?.some(({ kind, options }) => kind === "model" && options.some(({ value }) => value === model));
  const chosen = useQuery({ ...ask(model), enabled: model !== "" && known === true });
  const asked = known && model !== "" ? chosen : first;
  const models = first.data?.filter(({ kind }) => kind === "model") ?? [];
  return {
    // Only what is known for sure: with a failure nothing can be chosen, nor sent.
    data: first.isError || asked.isError || !asked.data ? undefined : [...models, ...asked.data.filter(({ kind }) => kind !== "model")],
    models: first.isError ? [] : models,
    isLoading: first.isLoading || asked.isLoading,
    error: first.error,
    // It is in the list and the agent does not take it: another one can still be chosen.
    refused: !first.isError && asked.isError,
  };
}

/** What the agent has changed, read again each time: it is what will be accepted. */
export function useChatChanges({ id }: ChatThread) {
  return useQuery({
    queryKey: chatKeys.changes(id),
    queryFn: () => request<ChatChanges>(`${thread(id)}/changes`),
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
  });
}

/** Only for an agent that costs money. */
export function useChatBudget(enabled: boolean) {
  return useQuery({
    queryKey: chatKeys.budget,
    queryFn: () => request<ChatBudget>("/chat/budget"),
    enabled,
    refetchOnWindowFocus: "always",
  });
}

export function useChatThreads() {
  return useQuery({
    queryKey: chatKeys.threads,
    queryFn: () => request<ChatThread[]>("/chat/threads"),
    refetchOnWindowFocus: true,
    refetchInterval: ({ state }) =>
      state.data?.some((item) => item.status === "running") ? 5000 : false,
  });
}

/** The threads that hold every word of `text`. While another search arrives, the last one stays. */
export function useThreadSearch(text: string) {
  return useQuery({
    queryKey: chatKeys.search(text),
    queryFn: () => post<FoundThread[]>("/chat/search", { text }),
    enabled: text !== "",
    placeholderData: keepPreviousData,
  });
}

/** The threads that discuss or created a backlog item, the newest first. */
export function useCardThreads(itemId: string, enabled: boolean) {
  return useQuery({
    queryKey: chatKeys.ofCard(itemId),
    queryFn: () => request<ChatThread[]>(ofCard(itemId)),
    enabled,
  });
}

export function useTaskThreads(taskId: string, enabled: boolean) {
  return useQuery({
    queryKey: chatKeys.ofTask(taskId),
    queryFn: () => request<ChatThread[]>(ofTask(taskId)),
    enabled,
  });
}

export function chatErrorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.detail;
  if (error instanceof TypeError) return "No hay conexión con el servidor.";
  return "Error inesperado.";
}
