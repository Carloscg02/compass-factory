import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createBot,
  listBotProposals,
  listBots,
  revokeBot,
  settleBotProposal,
  updateBot,
} from "@/api/endpoints";
import { queryKeys } from "@/api/keys";
import type { BotGrant } from "@/api/types";

export function useBots() {
  return useQuery({ queryKey: queryKeys.bots, queryFn: listBots });
}

function useBotChange<TInput, TResult>(change: (input: TInput) => Promise<TResult>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: change,
    onSettled: () => void queryClient.invalidateQueries({ queryKey: queryKeys.bots }),
  });
}

export function useCreateBot() {
  return useBotChange((body: { name: string; grants: BotGrant[] }) => createBot(body));
}

export function useUpdateBot() {
  return useBotChange(({ botId, ...body }: { botId: string; name: string; grants: BotGrant[] }) =>
    updateBot(botId, body),
  );
}

export function useRevokeBot() {
  return useBotChange((botId: string) => revokeBot(botId));
}

export function useBotProposals() {
  return useQuery({
    queryKey: queryKeys.botProposals,
    queryFn: listBotProposals,
    select: (data) => data.proposals,
  });
}

export function useSettleBotProposal() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ proposalId, how }: { proposalId: string; how: "accept" | "discard" }) =>
      settleBotProposal(proposalId, how),
    onSettled: () => void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot }),
  });
}
