import type { LucideIcon } from "lucide-react";
import { Factory, Inbox, ListTodo, MessageCircle, MessagesSquare } from "lucide-react";
import { useAttentionCount } from "@/features/attention/useAttentionCount";
import { useChatEnabled } from "@/features/chat/api";

/**
 * Declarative registry of top-level spaces. Adding `Cerebro`, `Vida` or an
 * external connector = appending an entry here; TabBar and Rail adapt.
 * `useBadge` is a hook (called unconditionally in a stable order).
 */
export type Space = {
  id: string;
  label: string;
  path: string;
  icon: LucideIcon;
  /** Match nested routes (e.g. /discovery/:id). `/` matches exactly. */
  end?: boolean;
  useBadge?: () => number;
  /** Hook too: a space that this server may not have. Hidden until it is known to exist. */
  useAvailable?: () => boolean | undefined;
};

export const SPACES: readonly Space[] = [
  { id: "attention", label: "Atención", path: "/", icon: Inbox, end: true, useBadge: useAttentionCount },
  { id: "backlog", label: "Backlog", path: "/backlog", icon: ListTodo },
  { id: "chat", label: "Chat", path: "/chat", icon: MessageCircle, useAvailable: useChatEnabled },
  { id: "discovery", label: "Discovery", path: "/discovery", icon: MessagesSquare },
  { id: "factory", label: "Fábrica", path: "/factory", icon: Factory },
];
