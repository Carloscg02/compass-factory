import { memo, useState } from "react";
import { cn } from "@/ui/cn";
import { Button } from "@/ui/Button";
import { Disclosure } from "@/ui/Disclosure";
import { SignalGlyph, SignalLabel } from "@/ui/Status";
import { SentImages } from "./Images";
import { DraftRow } from "./DraftRow";
import { Prose } from "./Prose";
import { arrangedLabel } from "./schedule";
import type { ChatItem } from "./types";

function Answer({ item }: { item: ChatItem }) {
  return (
    <div data-role="assistant" className="min-w-0">
      <Prose text={item.body} />
    </div>
  );
}

export function UserMessage({
  text,
  images = [],
  faded,
  onView,
}: {
  text: string;
  images?: string[];
  faded?: boolean;
  onView: (image: string) => void;
}) {
  return (
    <div className="flex flex-col gap-2">
      {images.length > 0 && <SentImages ids={images} faded={faded} onView={onView} />}
      {text && <UserBubble text={text} faded={faded} />}
    </div>
  );
}

function UserBubble({ text, faded }: { text: string; faded?: boolean }) {
  return (
    <div
      data-role="user"
      className={cn(
        "ml-auto w-fit max-w-[85%] rounded-control border border-border-subtle bg-surface-subtle px-3.5 py-2.5",
        "text-body text-text-primary whitespace-pre-wrap break-words lg:text-dense",
        faded && "opacity-60",
      )}
    >
      {text}
    </div>
  );
}

function Thought({ item }: { item: ChatItem }) {
  const [open, setOpen] = useState(false);
  return (
    <Disclosure
      summary={item.status === "open" ? "Pensando" : "Razonamiento"}
      open={open}
      onOpenChange={setOpen}
    >
      <p className="pl-4.5 text-dense text-text-secondary whitespace-pre-wrap break-words lg:text-meta">
        {item.body}
      </p>
    </Disclosure>
  );
}

const TOOL_VERB: Record<string, string> = {
  read: "Lee",
  search: "Busca",
  edit: "Edita",
  execute: "Ejecuta",
  fetch: "Consulta",
};

function Tool({ item }: { item: ChatItem }) {
  const { kind = "", title = "herramienta", denied } = item.data;
  const tone =
    item.status === "open" ? "running" : item.status === "done" ? "pass" : denied ? "attention" : "fail";
  return (
    <div className="flex min-w-0 items-center gap-2 font-mono text-meta text-text-secondary">
      <SignalGlyph tone={tone} active={item.status === "open"} />
      <span className="shrink-0 text-text-muted">{TOOL_VERB[kind] ?? "Usa"}</span>
      <span className="truncate">{title}</span>
      {denied && <span className="shrink-0 text-signal-attention">bloqueado: solo lectura</span>}
    </div>
  );
}

const PROBLEM: Record<string, string> = {
  agent_exited: "El agente se cerró a mitad de la respuesta.",
  agent_error: "El agente devolvió un error.",
  silent: "El agente dejó de responder y se detuvo.",
  too_long: "La respuesta superó el tiempo máximo y se detuvo.",
  no_room: "Queda poco sitio en el servidor y se detuvo. Descarta los cambios de algún hilo.",
  not_saved: "Parte de la respuesta no se pudo guardar. Comprueba el espacio en el servidor.",
  max_turn_requests: "El agente agotó los pasos permitidos antes de terminar.",
  server_restart: "El chat se reinició durante la respuesta.",
};

function End({ item, onRetry }: { item: ChatItem; onRetry?: () => void }) {
  const { reason = "", secs, tokens, detail } = item.data;
  if (item.status === "failed") {
    return (
      <div role="alert" className="flex flex-col items-start gap-1 border-y border-border-subtle py-3">
        <p className="inline-flex items-center gap-2 text-body font-medium text-text-primary lg:text-dense">
          <SignalGlyph tone="fail" />
          {PROBLEM[reason] ?? "La respuesta no se pudo completar."}
        </p>
        {detail && <p className="text-dense text-text-secondary lg:text-meta">{detail}</p>}
        {item.data.retry && <p className="text-dense text-text-secondary lg:text-meta">kband lo intentará otra vez en un minuto.</p>}
        <p className="text-dense text-text-secondary lg:text-meta">Lo escrito hasta aquí está guardado.</p>
        {onRetry && !item.data.retry && (
          <Button size="sm" className="mt-2" onClick={onRetry}>
            Reintentar
          </Button>
        )}
      </div>
    );
  }
  if (item.data.draft === "missing") {
    return (
      <div className="flex flex-col items-start gap-1 border-y border-border-subtle py-3">
        <p className="inline-flex items-center gap-2 text-body font-medium text-text-primary lg:text-dense">
          <SignalGlyph tone="attention" />
          El agente no ha escrito una ficha completa.
        </p>
        <p className="text-dense text-text-secondary lg:text-meta">No hay nada que guardar.</p>
        {onRetry && (
          <Button size="sm" className="mt-2" onClick={onRetry}>
            Pedirla otra vez
          </Button>
        )}
      </div>
    );
  }
  return (
    <p className="num font-mono text-meta text-text-muted">
      {reason === "cancelled" ? "Detenido" : "Listo"}
      {secs !== undefined && ` · ${secs.toLocaleString("es")} s`}
      {tokens !== undefined && ` · ${tokens.toLocaleString("es")} tokens`}
    </p>
  );
}

const when = ({ created_at }: ChatItem) =>
  new Date((created_at ?? 0) * 1000).toLocaleString("es", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

// Rows outside the viewport skip layout and paint, so long threads stay cheap.
export const MessageRow = memo(function MessageRow({
  item,
  onRetry,
  onReview,
  onView,
}: {
  item: ChatItem;
  onRetry?: () => void;
  onReview: (draft: ChatItem) => void;
  onView: (image: string) => void;
}) {
  let content;
  if (item.kind === "user")
    content = (
      <>
        {item.data.scheduled && <p className="mb-1 text-right text-meta text-text-muted">Tarea periódica{item.data.retry && " · Segundo intento"} · {when(item)}</p>}
        <UserMessage text={item.body} images={item.data.images} onView={onView} />
      </>
    );
  else if (item.kind === "text") content = <Answer item={item} />;
  else if (item.kind === "draft") content = <DraftRow item={item} onReview={onReview} />;
  else if (item.kind === "thought") content = <Thought item={item} />;
  else if (item.kind === "tool") content = <Tool item={item} />;
  else if (item.kind === "end") content = <End item={item} onRetry={onRetry} />;
  else
    content = (
      <p className="text-meta text-text-muted" title={item.data.at}>
        {item.data.reason === "state"
          ? item.data.unread
            ? "No se pudo leer el estado de tus proyectos. El agente lo sabe."
            : `Ha leído el estado de tus proyectos a las ${item.data.at?.split(" ")[0]}.`
          : item.data.reason === "sees"
            ? item.data.model
              ? `Este hilo sigue con ${item.data.model.split("/").at(-1)}, un modelo que ve imágenes.`
              : "Ahora mismo no hay un modelo que vea las imágenes de este hilo. El agente contesta sin ellas."
            : item.data.reason === "arranged"
              ? arrangedLabel(item.data.schedule)
            : item.data.reason === "missed"
              ? `La tarea periódica del ${when(item)} no se pudo hacer. ${item.data.detail ?? ""}`
              : item.data.reason === "context_restored"
                ? "El agente no recordaba este hilo. Continúa con el historial guardado en kband."
                : "Este aviso es de una versión más nueva. Recarga kband para verlo."}
      </p>
    );
  return (
    <li data-kind={item.kind} data-status={item.status} className="min-w-0 [contain-intrinsic-size:auto_5rem] [content-visibility:auto]">
      {content}
    </li>
  );
});

export function Waiting() {
  return (
    <li role="status">
      <SignalLabel tone="running" active>
        Trabajando…
      </SignalLabel>
    </li>
  );
}
