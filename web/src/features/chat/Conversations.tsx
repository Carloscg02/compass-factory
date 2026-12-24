import { formatRelativeTime, useNowMs } from "@/features/attention/time";
import { ButtonLink } from "@/ui/Button";
import { RowLink, RowList, Section } from "@/ui/Layout";
import { useChatEnabled, useTaskThreads } from "./api";
import type { ChatThread } from "./types";

/** The threads about something, with a way to start another. */
export function Conversations({ threads, newThread }: { threads: ChatThread[]; newThread: string }) {
  const now = useNowMs(60_000);
  return (
    <Section
      id="chat-threads"
      title="Conversaciones"
      count={threads.length}
      action={
        <ButtonLink variant="ghost" size="sm" to={newThread}>
          Empezar otra
        </ButtonLink>
      }
    >
      <RowList label="Conversaciones">
        {threads.map((thread) => (
          <li key={thread.id} className="min-w-0">
            <RowLink
              to={`/chat/${thread.id}`}
              title={thread.title}
              meta={<span>{thread.agent}</span>}
              trailing={
                <span className="num">
                  {formatRelativeTime(new Date(thread.updated_at * 1000).toISOString(), now)}
                </span>
              }
            />
          </li>
        ))}
      </RowList>
    </Section>
  );
}

/** The way from a task to the chat. Nothing where there is no chat. */
export function TaskConversations({ taskId }: { taskId: string }) {
  const enabled = useChatEnabled() === true;
  const { data: threads, isError } = useTaskThreads(taskId, enabled);
  const newThread = `/chat/nuevo?tarea=${encodeURIComponent(taskId)}`;
  // An older chat service knows nothing of tasks, and one that is down cannot answer.
  if (!enabled || (isError && !threads)) return null;
  if (threads && threads.length > 0) return <Conversations threads={threads} newThread={newThread} />;
  return (
    <div className="flex min-w-0 flex-wrap items-center justify-between gap-2 border-b border-border-subtle px-4 py-3 lg:px-6">
      <p className="min-w-0 text-dense text-text-secondary">
        El agente conoce esta tarea: qué hizo, por qué se detuvo y qué cambió.
      </p>
      <ButtonLink size="sm" to={newThread}>
        Preguntar en el chat
      </ButtonLink>
    </div>
  );
}
