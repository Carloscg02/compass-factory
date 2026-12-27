import type { UseQueryResult } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { formatRelativeTime, useNowMs } from "@/features/attention/time";
import { cn } from "@/ui/cn";
import { SearchField, SelectField } from "@/ui/Field";
import { MetaSep, RowLink, RowList } from "@/ui/Layout";
import { EmptyState, QueryState, SkeletonRows } from "@/ui/States";
import { SignalGlyph } from "@/ui/Status";
import { useThreadSearch } from "./api";
import { repeatLabel } from "./schedule";
import type { ChatThread, FoundThread } from "./types";

/** Long enough not to ask for every letter, short enough not to be noticed. */
const TYPING_MS = 250;

export function ThreadList({
  query,
  activeId,
}: {
  query: UseQueryResult<ChatThread[]>;
  activeId?: string;
}) {
  const [typed, setTyped] = useState("");
  const [wanted, setWanted] = useState("");
  const [project, setProject] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setWanted(typed.trim()), TYPING_MS);
    return () => clearTimeout(timer);
  }, [typed]);
  const searching = typed.trim() !== "" && wanted !== "";
  const found = useThreadSearch(wanted);
  // The rows of the search before this one stay, faded, until the new ones arrive.
  const stale = found.isPlaceholderData || typed.trim() !== wanted;
  const projects = useMemo(
    () =>
      [...new Set((query.data ?? []).map((thread) => thread.repo).filter(Boolean))].sort((a, b) =>
        a.localeCompare(b),
      ),
    [query.data],
  );
  // Only an actual list response can remove the current selection.
  if (query.isSuccess && !query.isPlaceholderData && project && !projects.includes(project)) {
    setProject("");
  }

  return (
    <>
      {(query.data?.length ?? 0) > 0 && (
        <div className="flex flex-col gap-3 border-b border-border-subtle px-4 py-3 lg:px-6">
          <SelectField
            label="Proyecto"
            value={project}
            onChange={(event) => setProject(event.target.value)}
            placeholder="Todos los proyectos"
            options={projects.map((repo) => ({ value: repo, label: repo }))}
          />
          <div role="search">
            <SearchField
              label="Buscar en los hilos"
              placeholder="Buscar en los hilos"
              maxLength={200}
              value={typed}
              onValue={setTyped}
            />
          </div>
        </div>
      )}
      {searching ? (
        <QueryState
          query={found}
          isEmpty={(threads) => byProject(threads, project).length === 0}
          loading={<SkeletonRows count={4} label="Buscando" />}
          empty={
            <EmptyState
              title="Sin resultados"
              description={project
                ? "Prueba con menos palabras o elige otro proyecto."
                : "Ningún hilo contiene todas esas palabras. Prueba con menos."}
            />
          }
          errorTitle="No se pudo buscar"
        >
          {(threads) => (
            <div aria-busy={stale} className={cn(stale && "opacity-50")}>
              {stale && (
                <span role="status" className="sr-only">
                  Buscando
                </span>
              )}
              <Rows label="Resultados" threads={byProject(threads, project)} activeId={activeId} />
            </div>
          )}
        </QueryState>
      ) : (
        <QueryState
          query={query}
          isEmpty={(threads) => byProject(threads, project).length === 0}
          loading={<SkeletonRows count={4} label="Cargando hilos" />}
          empty={
            <EmptyState
              title="Aún no hay hilos"
              description="Pregunta sobre un proyecto o sobre cualquier otra cosa."
            />
          }
          errorTitle="No se pudieron cargar los hilos"
        >
          {(threads) => <Rows label="Hilos" threads={byProject(threads, project)} activeId={activeId} />}
        </QueryState>
      )}
    </>
  );
}

function byProject<T extends { repo: string }>(threads: T[], project: string): T[] {
  return project ? threads.filter((thread) => thread.repo === project) : threads;
}

function Rows({
  label,
  threads,
  activeId,
}: {
  label: string;
  threads: (ChatThread & Partial<FoundThread>)[];
  activeId?: string;
}) {
  const now = useNowMs(60_000);
  return (
    <RowList label={label}>
      {threads.map((thread) => (
        <li key={thread.id} className="min-w-0">
          <RowLink
            to={`/chat/${thread.id}`}
            aria-current={thread.id === activeId ? "true" : undefined}
            className={cn(thread.id === activeId && "bg-surface-subtle")}
            title={thread.title}
            meta={thread.match ? <Match match={thread.match} /> : <Facts thread={thread} />}
            trailing={
              <span className="num">{formatRelativeTime(new Date(thread.updated_at * 1000).toISOString(), now)}</span>
            }
          />
        </li>
      ))}
    </RowList>
  );
}

function Match({ match: [before, word, after] }: { match: [string, string, string] }) {
  return (
    <span className="line-clamp-2 min-w-0 break-words">
      {before}
      <mark className="bg-transparent font-medium text-text-primary">{word}</mark>
      {after}
    </span>
  );
}

function Facts({ thread }: { thread: ChatThread }) {
  return (
    <>
      {thread.about && (
        <>
          <span className="min-w-0 truncate">{thread.about.title}</span>
          <MetaSep />
        </>
      )}
      <span>{thread.repo || "General"}</span>
      <MetaSep />
      <span>{thread.agent}</span>
      {thread.schedule && (
        <>
          <MetaSep />
          <span>{thread.schedule.paused ? "En pausa" : repeatLabel(thread.schedule)}</span>
        </>
      )}
      {thread.status === "running" && (
        <>
          <MetaSep />
          <span className="inline-flex items-center gap-1.5">
            <SignalGlyph tone="running" active />
            Respondiendo
          </span>
        </>
      )}
    </>
  );
}
