import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Plus } from "lucide-react";
import { useCallback } from "react";
import { useNavigate, useParams } from "react-router";
import { ViewHeader } from "@/shell/AppShell";
import { Button, IconButton } from "@/ui/Button";
import { cn } from "@/ui/cn";
import { EmptyState } from "@/ui/States";
import { chatKeys, useChatEnabled, useChatThreads } from "./api";
import { NewThread } from "./NewThread";
import { ThreadList } from "./ThreadList";
import { ThreadView } from "./ThreadView";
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
  const thread = threads.data?.find((item) => item.id === threadId);
  const title = isNew ? "Hilo nuevo" : threadId ? (thread?.title ?? "Hilo") : "Chat";

  const refreshList = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: chatKeys.threads });
  }, [queryClient]);

  return (
    <div
      style={area}
      className={cn(
        "lg:static lg:flex lg:h-dvh lg:translate-none lg:flex-col",
        // On a phone an open thread takes the whole screen, above the keyboard.
        threadId &&
          "fixed inset-x-0 top-0 z-30 flex h-(--chat-height) translate-y-(--chat-top) flex-col bg-surface",
      )}
    >
      <ViewHeader
        title={title}
        displayTitle={!threadId}
        subtitle={thread && `${thread.repo} · ${thread.agent}`}
        leading={
          threadId ? (
            <IconButton label="Volver a los hilos" onClick={() => navigate("/chat")} className="lg:hidden">
              <ArrowLeft aria-hidden="true" className="size-5" strokeWidth={1.5} />
            </IconButton>
          ) : undefined
        }
        actions={
          // Hidden through a wrapper: the display class of the button itself would win.
          <span className={cn(threadId && "hidden lg:block")}>
            <Button size="sm" onClick={() => navigate(`/chat/${NEW}`)}>
              <Plus aria-hidden="true" className="size-4" strokeWidth={1.5} />
              Hilo nuevo
            </Button>
          </span>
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
            <ThreadView key={threadId} id={threadId} onChanged={refreshList} />
          ) : (
            <EmptyState title="Elige un hilo" description="O empieza uno nuevo para preguntar sobre un repositorio." />
          )}
        </div>
      </div>
    </div>
  );
}
