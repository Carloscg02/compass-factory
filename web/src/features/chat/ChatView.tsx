import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Pencil, Plus } from "lucide-react";
import { useCallback, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { ViewHeader } from "@/shell/AppShell";
import { Button, IconButton } from "@/ui/Button";
import { cn } from "@/ui/cn";
import { EmptyState } from "@/ui/States";
import { chatKeys, useChatEnabled, useChatThreads } from "./api";
import { NewThread } from "./NewThread";
import { Notices } from "./Notices";
import { ThreadList } from "./ThreadList";
import { ThreadOptions } from "./ThreadOptions";
import { ThreadView } from "./ThreadView";
import { repeatLabel } from "./schedule";
import type { ChatThread } from "./types";
import { useVisibleArea } from "./useVisibleArea";

const NEW = "nuevo";

export function ChatView() {
  const enabled = useChatEnabled();
  if (enabled === false) {
    return (
      <>
        <ViewHeader title="Chat" />
        <EmptyState
          title="El chat no está activado"
          description="Este servidor no tiene configurado el servicio de chat."
        />
      </>
    );
  }
  return <Chat />;
}

function Chat() {
  const { threadId } = useParams<{ threadId?: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const threads = useChatThreads();
  const area = useVisibleArea();
  const isNew = threadId === NEW;
  const [opened, setOpened] = useState<ChatThread | null>(null);
  const [managing, setManaging] = useState(false);
  const [shown, setShown] = useState(threadId);
  if (shown !== threadId) {
    // The options of one thread must not open over another.
    setShown(threadId);
    setManaging(false);
  }
  // The list may not have an old thread, and knows less than the thread itself.
  const thread = opened?.id === threadId ? opened : threads.data?.find((item) => item.id === threadId);
  const title = isNew ? "Hilo nuevo" : threadId ? (thread?.title ?? "Hilo") : "Chat";

  const refreshList = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: chatKeys.threads });
  }, [queryClient]);

  return (
    <div
      style={area}
      className={cn(
        "lg:static lg:flex lg:h-[calc(100dvh-var(--update-bar))] lg:translate-none lg:flex-col",
        // On a phone an open thread takes the whole screen, above the keyboard.
        threadId &&
          "fixed inset-x-0 top-(--update-bar) z-30 flex h-[calc(var(--chat-height)-var(--update-bar))] translate-y-(--chat-top) flex-col bg-surface",
      )}
    >
      <ViewHeader
        title={title}
        displayTitle={!threadId}
        subtitle={thread && [thread.repo || "General", thread.agent, thread.options?.model, thread.work && "cambia código", thread.schedule && (thread.schedule.paused ? "en pausa" : repeatLabel(thread.schedule))].filter(Boolean).join(" · ")}
        leading={
          threadId ? (
            <IconButton label="Volver a los hilos" onClick={() => navigate("/chat")} className="lg:hidden">
              <ArrowLeft aria-hidden="true" className="size-5" strokeWidth={1.5} />
            </IconButton>
          ) : undefined
        }
        actions={
          <>
            {thread && opened === thread && (
              <IconButton label="Opciones del hilo" onClick={() => setManaging(true)}>
                <Pencil aria-hidden="true" className="size-5" strokeWidth={1.5} />
              </IconButton>
            )}
            {/* Hidden through a wrapper: the display class of the button itself would win. */}
            <span className={cn("flex items-center gap-1", threadId && "hidden lg:flex")}>
              <Notices />
              <Button size="sm" onClick={() => navigate(`/chat/${NEW}`)}>
                <Plus aria-hidden="true" className="size-4" strokeWidth={1.5} />
                Hilo nuevo
              </Button>
            </span>
          </>
        }
      />
      <div className="flex min-h-0 min-w-0 flex-1">
        <nav
          aria-label="Hilos del chat"
          className={cn(
            "min-w-0 flex-1 lg:block lg:max-w-rail lg:overflow-y-auto lg:border-r lg:border-border-subtle",
            threadId && "hidden",
          )}
        >
          <ThreadList query={threads} activeId={threadId} />
        </nav>
        <div className={cn("min-w-0 flex-1 flex-col lg:flex", threadId ? "flex" : "hidden")}>
          {isNew ? (
            <NewThread />
          ) : threadId ? (
            <ThreadView key={threadId} id={threadId} onThread={setOpened} onChanged={refreshList} />
          ) : (
            <EmptyState title="Elige un hilo" description="O empieza uno nuevo, sobre un proyecto o sobre cualquier otra cosa." />
          )}
        </div>
      </div>
      {managing && thread && (
        <ThreadOptions
          key={thread.id}
          thread={thread}
          onClose={() => setManaging(false)}
          onRenamed={setOpened}
          onDeleted={() => {
            setManaging(false);
            void navigate("/chat", { replace: true });
          }}
        />
      )}
    </div>
  );
}
