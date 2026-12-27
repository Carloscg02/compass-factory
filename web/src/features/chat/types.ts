import type { BacklogItem, BacklogPriority } from "@/api/types";

export type DraftMode = "create" | "update";

/** What a person writes in a backlog item. */
export interface Card {
  title: string;
  summary: string;
  priority: BacklogPriority;
  details_md: string;
}

export type ItemKind = "user" | "text" | "draft" | "thought" | "tool" | "note" | "end";
export type ItemStatus = "open" | "done" | "failed" | "interrupted";

export interface ChatItem {
  id: string;
  /** Order inside the thread. */
  pos: number;
  /** Global revision of its last change. */
  rev: number;
  kind: ItemKind;
  body: string;
  status: ItemStatus;
  client_id: string | null;
  /** In seconds. */
  created_at?: number;
  thread_id: string;
  data: {
    reason?: string;
    /** In a note about the state of the projects, when it was read. */
    at?: string;
    /** And that it could not be read. */
    unread?: boolean;
    detail?: string;
    secs?: number;
    tokens?: number;
    title?: string;
    kind?: string;
    path?: string;
    denied?: boolean;
    /** In a request, what was asked for; at the end of a turn, that the agent did not write it. */
    draft?: DraftMode | "missing";
    /** A message that kband sent when it was its time. */
    scheduled?: boolean;
    /** It says what a thread will repeat: nobody has been asked yet. */
    arranged?: boolean;
    /** What is arranged. Null: it no longer repeats. */
    schedule?: Omit<ChatSchedule, "text" | "paused"> | null;
    /** In that message, that it is the second try. At the end of an answer, that there will be one. */
    retry?: boolean;
    /** The images sent with a message. */
    images?: string[];
    /** The model that looks at them from now on. */
    /** `null`: none that can see. */
    model?: string | null;
    /** A proposal: `card` only when it is complete, `saved` once the person saves it. */
    mode?: DraftMode;
    card?: Card;
    item_id?: string;
    base_rev?: string;
    saved?: { item_id: string; title: string };
  };
}

/** When something is asked again: `at` is HH:MM and `day` the one of the week, from Monday. */
export interface ChatRepeat {
  every: "hour" | "day" | "weekdays" | "week";
  at: string;
  day: number;
  zone: string;
}

/** `next_at` in seconds; null while it is paused. */
export interface ChatSchedule extends ChatRepeat {
  text: string;
  paused: boolean;
  next_at: number | null;
}

export interface ChatThread {
  id: string;
  title: string;
  agent: string;
  /** Empty: about none. */
  repo: string;
  status: "idle" | "running";
  rev: number;
  updated_at: number;
  /** The backlog item or the task it discusses. */
  about: { item_id: string; title: string } | { task_id: string; title: string } | null;
  /** What was chosen in it. An older service does not say. */
  options?: Record<string, string>;
  /** Null: its agent only reads. `copy`: it has begun one. `pr`: where its changes were proposed. */
  work?: { copy: boolean; pr: string } | null;
  /** What it asks by itself, and when. An older service has none. */
  schedule?: ChatSchedule | null;
}

/** What an agent has changed. `mark` tells these changes from any other; empty without any. */
export interface ChatChanges {
  patch: string;
  mark: string;
}

/** `match` is the text before, the word found and the text after; null if only the title has it. */
export interface FoundThread extends ChatThread {
  match: [string, string, string] | null;
}

/** A piece of streamed text. `offset` counts UTF-16 units, like JavaScript strings. */
export interface ChatDelta {
  id: string;
  offset: number;
  text: string;
  rev: number;
}

export interface ChatPage {
  thread: ChatThread;
  items: ChatItem[];
  more: boolean;
  rev: number;
}

/** An agent of the person and, while it is being connected, how that goes. */
export interface ChatAccount {
  name: string;
  label: string;
  connected: boolean;
  attempt: {
    state: "starting" | "waiting" | "checking" | "done" | "failed";
    url: string;
    /** What to type in the page, when `asks` is false. */
    code: string;
    detail: string;
    /** It waits for a code from the page. */
    asks: boolean;
  } | null;
}

export interface ChatMeta {
  /** `images`: it can be shown images. `billed`: it costs money. `works`: it can change code. An older service says none. */
  agents: { name: string; label: string; images?: boolean; billed?: boolean; works?: boolean }[];
  repos: string[];
  /** Whether there are threads about no repository. An older service has none. */
  general?: boolean;
  /** Whether a thread can repeat. An older service cannot. */
  schedules?: boolean;
  /** What repeats waits for its time. In an older service it is also done at once. */
  waits?: boolean;
  /** The key its notices are signed with. An older service has none. */
  push_key?: string | null;
}

/** Something that can be chosen of an agent. `value`: what it uses when nothing is. */
export interface ChatChoice {
  id: string;
  kind: "model" | "effort";
  value: string | null;
  options: { value: string; name: string }[];
}

/** The messages of this month for agents that cost money. Null: no limit. `reason`: why none can be sent. */
export interface ChatBudget {
  remaining: number | null;
  reason: string | null;
}

export interface NewChatThread {
  agent: string;
  repo: string;
  client_id: string;
  text: string;
  images: string[];
  /** Only what the person chose. */
  options?: Record<string, string>;
  works?: boolean;
  schedule?: ChatRepeat;
}

export interface SavedDraft {
  item: BacklogItem;
  noted: boolean;
}
