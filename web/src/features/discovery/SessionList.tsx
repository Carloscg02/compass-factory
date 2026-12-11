import { useDiscoverySessions } from "@/hooks/useDiscovery";
import { formatRelativeTime, useNowMs } from "@/features/attention/time";
import { Button } from "@/ui/Button";
import { MetaSep, RowLink, RowList } from "@/ui/Layout";
import { EmptyState, QueryState, SkeletonRows } from "@/ui/States";
import { SignalGlyph } from "@/ui/Status";
import { cn } from "@/ui/cn";
import { discoveryLabel, discoveryTone } from "./discoveryStatus";

export function SessionList({
  activeSessionId,
  onNewSession,
}: {
  activeSessionId?: string;
  onNewSession: () => void;
}) {
  const sessionsQuery = useDiscoverySessions();
  const now = useNowMs(60_000);

  return (
    <QueryState
      query={sessionsQuery}
      isEmpty={(sessions) => sessions.length === 0}
      loading={<SkeletonRows count={4} label="Cargando sesiones de Discovery" />}
      empty={
        <EmptyState
          title="Sin sesiones de Discovery"
          description="Inicia una conversación para explorar una idea antes de lanzarla a la fábrica."
          action={
            <Button variant="primary" size="sm" onClick={onNewSession}>
              Nueva sesión
            </Button>
          }
        />
      }
      errorTitle="No se pudieron cargar las sesiones"
    >
      {(sessions) => (
        <RowList label="Sesiones de Discovery">
          {sessions.map((session) => {
            const isActive = session.session_id === activeSessionId;
            return (
              <li key={session.session_id} className="min-w-0">
                <RowLink
                  to={`/discovery/${encodeURIComponent(session.session_id)}`}
                  aria-current={isActive ? "true" : undefined}
                  className={cn(isActive && "bg-surface-subtle")}
                  leading={
                    <SignalGlyph
                      tone={discoveryTone(session.status)}
                      active={session.status === "ACTIVE"}
                    />
                  }
                  title={session.initial_idea}
                  meta={
                    <>
                      <span>{session.repo_alias}</span>
                      <MetaSep />
                      <span className="num font-mono">{session.turns.length} turnos</span>
                      <MetaSep />
                      <span className="font-mono uppercase">{discoveryLabel(session.status)}</span>
                    </>
                  }
                  trailing={
                    <span className="num">{formatRelativeTime(session.updated_at, now)}</span>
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
