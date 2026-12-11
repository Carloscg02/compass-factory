import { useState } from "react";
import { ArrowLeft, Plus } from "lucide-react";
import { useNavigate, useParams } from "react-router";
import { useMeta } from "@/hooks/useMeta";
import { ViewHeader } from "@/shell/AppShell";
import { Button, IconButton } from "@/ui/Button";
import { EmptyState } from "@/ui/States";
import { cn } from "@/ui/cn";
import { NewSessionSheet } from "./NewSessionSheet";
import { SessionChat } from "./SessionChat";
import { SessionList } from "./SessionList";

export function DiscoveryView() {
  const params = useParams<{ sessionId?: string; "*"?: string }>();
  const navigate = useNavigate();
  const metaQuery = useMeta();
  const [newOpen, setNewOpen] = useState(false);

  const rawId = params.sessionId ?? params["*"]?.split("/")[0];
  const sessionId = rawId && rawId.length > 0 ? decodeURIComponent(rawId) : undefined;

  return (
    <>
      <ViewHeader
        title="Discovery"
        leading={
          sessionId ? (
            <IconButton
              label="Volver a sesiones"
              onClick={() => navigate("/discovery")}
              className="lg:hidden"
            >
              <ArrowLeft aria-hidden="true" className="size-5" strokeWidth={1.5} />
            </IconButton>
          ) : undefined
        }
        actions={
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setNewOpen(true)}
            className={sessionId ? "hidden lg:inline-flex" : undefined}
          >
            <Plus aria-hidden="true" className="size-4" strokeWidth={1.5} />
            Nueva sesión
          </Button>
        }
      />

      <div className="min-w-0 lg:grid lg:min-h-[calc(100dvh-3.5rem)] lg:grid-cols-[16.25rem_minmax(0,1fr)]">
        <div
          className={cn(
            "min-w-0 lg:border-r lg:border-border-subtle",
            sessionId ? "hidden lg:block" : "block",
          )}
        >
          <SessionList activeSessionId={sessionId} onNewSession={() => setNewOpen(true)} />
        </div>

        <div className={cn("min-w-0", sessionId ? "block" : "hidden lg:block")}>
          {sessionId ? (
            <SessionChat key={sessionId} sessionId={sessionId} meta={metaQuery.data} />
          ) : (
            <EmptyState
              title="Selecciona una sesión o inicia una nueva"
              description="Explora ideas con el asistente antes de convertirlas en tareas de la fábrica."
              action={
                <Button variant="primary" size="sm" onClick={() => setNewOpen(true)}>
                  Nueva sesión
                </Button>
              }
            />
          )}
        </div>
      </div>

      <NewSessionSheet
        open={newOpen}
        onClose={() => setNewOpen(false)}
        meta={metaQuery.data}
      />
    </>
  );
}
