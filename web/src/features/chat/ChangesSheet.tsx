import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { DiffFile } from "@/features/diff/DiffFile";
import { parseUnifiedDiff } from "@/features/diff/parseUnifiedDiff";
import { Button } from "@/ui/Button";
import { TextField } from "@/ui/Field";
import { Sheet } from "@/ui/Sheet";
import { EmptyState, QueryState, SkeletonRows } from "@/ui/States";
import { chatApi, chatErrorMessage, chatKeys, useChatChanges } from "./api";
import type { ChatThread } from "./types";

const MAX_TITLE = 200;
/** What GitHub runs by itself. */
const AUTOMATION = /^diff --git .*[ /"]\.github\//m;

/** What the agent has changed in its copy, to propose it in a pull request or to throw it away. */
export function ChangesSheet({ thread, onClose }: { thread: ChatThread; onClose: () => void }) {
  const queryClient = useQueryClient();
  const query = useChatChanges(thread);
  const patch = query.data?.patch ?? "";
  const files = useMemo(() => parseUnifiedDiff(patch).files, [patch]);
  const [title, setTitle] = useState(thread.title);
  const [confirming, setConfirming] = useState(false);
  const pr = thread.work?.pr;
  const mark = query.data?.mark ?? "";

  const propose = useMutation({
    mutationFn: () => chatApi.deliver(thread.id, mark, title.trim()),
    // It may have been refused because they are other changes now.
    onError: () => void queryClient.invalidateQueries({ queryKey: chatKeys.changes(thread.id) }),
  });
  const discard = useMutation({ mutationFn: () => chatApi.discard(thread.id), onSuccess: onClose });
  const link = propose.data?.url ?? pr;
  const busy = propose.isPending || discard.isPending;

  if (confirming) {
    return (
      <Sheet
        open
        onClose={() => setConfirming(false)}
        title="¿Descartar los cambios?"
        footer={
          <>
            <Button autoFocus onClick={() => setConfirming(false)}>
              Cancelar
            </Button>
            <Button variant="danger" busy={discard.isPending} onClick={() => discard.mutate()}>
              Descartar
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-3 px-4 py-4 text-body lg:px-6 lg:text-dense">
          <p className="text-text-secondary">
            Se borra la copia con todo lo que el agente ha hecho en ella. La conversación sigue, y tu próximo mensaje
            empezará con una copia nueva y al día.{link && " El PR que ya está abierto no se toca."}
          </p>
          {discard.error && (
            <p role="alert" className="text-signal-fail">
              {chatErrorMessage(discard.error)}
            </p>
          )}
        </div>
      </Sheet>
    );
  }

  return (
    <Sheet
      open
      onClose={onClose}
      title="Cambios del agente"
      footer={
        <>
          <Button variant="danger" className="mr-auto" disabled={busy} onClick={() => setConfirming(true)}>
            Descartar
          </Button>
          <Button
            variant="primary"
            busy={propose.isPending}
            disabled={files.length === 0 || !title.trim() || query.isFetching || busy}
            onClick={() => propose.mutate()}
          >
            {link ? "Actualizar PR" : "Crear PR"}
          </Button>
        </>
      }
    >
      <QueryState
        query={query}
        isEmpty={() => files.length === 0}
        loading={<SkeletonRows count={4} label="Cargando los cambios" />}
        empty={<EmptyState title="El agente no ha cambiado nada" description="Cuando lo haga, lo verás aquí." />}
        errorTitle="No se pueden mostrar los cambios"
      >
        {() => (
          <>
            <div className="flex flex-col gap-3 border-b border-border-subtle px-4 py-4 lg:px-6">
              {link ? (
                <a
                  href={link}
                  target="_blank"
                  rel="noreferrer"
                  className="text-body font-medium underline underline-offset-4 lg:text-dense"
                >
                  Ver el PR en GitHub
                </a>
              ) : (
                <TextField
                  label="Título del PR"
                  value={title}
                  maxLength={MAX_TITLE}
                  onChange={(event) => setTitle(event.target.value)}
                />
              )}
              <p className="text-dense text-text-secondary lg:text-meta">
                Nada llega a tu proyecto hasta que fusiones el PR en GitHub.
              </p>
              {AUTOMATION.test(patch) && (
                <p role="note" className="text-dense text-signal-attention lg:text-meta">
                  Cambia la automatización de GitHub, que se ejecuta al crear el PR. Revísala antes.
                </p>
              )}
              {propose.error && (
                <p role="alert" className="text-dense text-signal-fail lg:text-meta">
                  {chatErrorMessage(propose.error)}
                </p>
              )}
              {propose.isSuccess && (
                <p role="status" className="text-dense text-signal-pass lg:text-meta">
                  Los cambios ya están en el PR.
                </p>
              )}
            </div>
            {files.map((file) => (
              <DiffFile key={file.id} file={file} />
            ))}
          </>
        )}
      </QueryState>
    </Sheet>
  );
}
