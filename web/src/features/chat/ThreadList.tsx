import type { UseQueryResult } from "@tanstack/react-query";
import { formatRelativeTime, useNowMs } from "@/features/attention/time";
import { cn } from "@/ui/cn";
import { MetaSep, RowLink, RowList } from "@/ui/Layout";
import { EmptyState, QueryState, SkeletonRows } from "@/ui/States";
import { SignalGlyph } from "@/ui/Status";
import type { ChatThread } from "./types";

export function ThreadList({
  query,
  activeId,
}: {
  query: UseQueryResult<ChatThread[]>;
  activeId?: string;
}) {
  const now = useNowMs(60_000);
  return (
    <QueryState
      query={query}
      isEmpty={(threads) => threads.length === 0}
      loading={<SkeletonRows count={4} label="Cargando hilos" />}
      empty={
        <EmptyState
          title="Aún no hay hilos"
          description="Pregunta algo sobre un repositorio. El agente puede leerlo, pero no modificarlo."
        />
      }
      errorTitle="No se pudieron cargar los hilos"
    >
      {(threads) => (
        <RowList label="Hilos">
          {threads.map((thread) => {
            const running = thread.status === "running";
            return (
              <li key={thread.id} className="min-w-0">
                <RowLink
                  to={`/chat/${thread.id}`}
                  aria-current={thread.id === activeId ? "true" : undefined}
                  className={cn(thread.id === activeId && "bg-surface-subtle")}
                  title={thread.title}
                  meta={
                    <>
                      {thread.about && (
                        <>
                          <span className="min-w-0 truncate">{thread.about.title}</span>
                          <MetaSep />
                        </>
                      )}
                      <span>{thread.repo}</span>
                      <MetaSep />
                      <span>{thread.agent}</span>
                      {running && (
                        <>
                          <MetaSep />
                          <span className="inline-flex items-center gap-1.5">
                            <SignalGlyph tone="running" active />
                            Respondiendo
                          </span>
                        </>
                      )}
                    </>
                  }
                  trailing={
                    <span className="num">
                      {formatRelativeTime(new Date(thread.updated_at * 1000).toISOString(), now)}
                    </span>
                  }
                />
              </li>
            );
          })}
        </RowList>
      )}
    </QueryState>
  );
}
