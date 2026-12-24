import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type ReactNode } from "react";
import { ApiError } from "@/api/client";
import { queryKeys } from "@/api/keys";
import type { BacklogItem, BacklogPriority } from "@/api/types";
import { useBacklogItem, useBacklogItems } from "@/hooks/useBacklog";
import { Button } from "@/ui/Button";
import { cn } from "@/ui/cn";
import { SelectField, TextArea, TextField } from "@/ui/Field";
import { Segmented } from "@/ui/Segmented";
import { Sheet } from "@/ui/Sheet";
import { ErrorState, SkeletonRows } from "@/ui/States";
import { chatApi, chatErrorMessage } from "./api";
import { lineDiff, type DiffLine } from "./lineDiff";
import { readLocal, reviewName, writeLocal } from "./localText";
import type { Card, ChatItem, ChatThread } from "./types";

const PRIORITIES = (["P0", "P1", "P2", "P3"] as const).map((value) => ({ value, label: value }));
/** Equal lines kept around each change. */
const AROUND = 2;

type Reviewed = Card & {
  parent_id?: string;
  /** The text now in the backlog, when it was saved but the thread could not be told. */
  unnoted?: string;
};

const UNNOTED = "La ficha está guardada, pero no se ha podido anotar en el hilo.";

/** What the person corrects survives closing the sheet, a failed save and a reload. */
function useReviewed(draft: ChatItem, card: Card) {
  const name = reviewName(draft.id);
  const [reviewed, setReviewed] = useState<Reviewed>(() => {
    try {
      return { ...card, ...(JSON.parse(readLocal(name)) as Partial<Reviewed> | null) };
    } catch {
      return card;
    }
  });
  const change = (fields: Partial<Reviewed>) => {
    const next = { ...reviewed, ...fields };
    setReviewed(next);
    writeLocal(name, JSON.stringify(next));
  };
  return { reviewed, change, forget: () => writeLocal(name, "") };
}

export function DraftSheet({
  thread,
  draft,
  onClose,
}: {
  thread: ChatThread;
  draft: ChatItem;
  onClose: () => void;
}) {
  const { card, item_id: updated, saved } = draft.data;
  // An item that exists is compared with the proposal; a new one only takes its phase from there.
  const existing = saved?.item_id ?? updated;
  const subject = thread.about && "item_id" in thread.about ? thread.about.item_id : undefined;
  const about = useBacklogItem(existing ?? subject);
  if (!card) return null;
  if (!existing) {
    const item = about.data?.item;
    const phase = about.isLoading ? undefined : item?.kind === "phase" ? item.item_id : (item?.parent_id ?? "");
    return <Review thread={thread} draft={draft} card={card} phase={phase} onClose={onClose} />;
  }
  if (about.data) {
    return <Review thread={thread} draft={draft} card={card} current={about.data.item} onClose={onClose} />;
  }
  return (
    <Sheet
      open
      onClose={onClose}
      title="Actualizar ficha"
      footer={saved && about.error && <Discard draft={draft} onClose={onClose} />}
    >
      {about.error ? (
        <ErrorState title="No se pudo cargar la ficha" error={about.error} onRetry={() => void about.refetch()} />
      ) : (
        <SkeletonRows count={3} label="Cargando la ficha" />
      )}
    </Sheet>
  );
}

/** Drops a correction to a proposal that was saved without it. */
function Discard({ draft, onClose, disabled }: { draft: ChatItem; onClose: () => void; disabled?: boolean }) {
  return (
    <Button
      variant="ghost"
      disabled={disabled}
      onClick={() => {
        writeLocal(reviewName(draft.id), "");
        onClose();
      }}
    >
      Descartar
    </Button>
  );
}

function Review({
  thread,
  draft,
  card,
  current,
  phase,
  onClose,
}: {
  thread: ChatThread;
  draft: ChatItem;
  card: Card;
  /** The item to update. Without it, a new one is created. */
  current?: BacklogItem;
  /** The phase to suggest for a new item. Undefined while it is not known. */
  phase?: string;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const { reviewed, change, forget } = useReviewed(draft, card);
  // The comparison only moves on when the person is told, never under their eyes.
  const [seen, setSeen] = useState(current);
  const [view, setView] = useState<"changes" | "edit">(current ? "changes" : "edit");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { parent_id: chosen, unnoted, ...fields } = reviewed;
  const phases = useBacklogItems({ repo: thread.repo, kind: "phase" });
  const options = (phases.data ?? []).filter((item) => item.kind === "phase");
  // What is saved is what the field shows: a phase that is gone counts as none.
  const wanted = chosen ?? phase;
  const parent = options.some((item) => item.item_id === wanted) ? wanted! : "";
  const settling = !seen && (phases.isLoading || wanted === undefined);
  const lines = useMemo(() => (seen ? lineDiff(asText(seen), asText(reviewed)) : []), [seen, reviewed]);
  const same = Boolean(seen) && lines.every(({ type }) => type === " ");
  const { base_rev: base, saved } = draft.data;
  const moved = Boolean(seen && base && !saved) && seen!.content_rev !== base;
  const onlyNote = Boolean(unnoted) && (same || !seen);
  const alert = error ?? (onlyNote ? UNNOTED : null);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const base_rev = seen?.content_rev ?? unnoted;
      const target = base_rev ? { base_rev } : { parent_id: parent || null };
      const { item, noted } = await chatApi.save(thread.id, draft.id, {
        ...fields,
        title: fields.title.trim(),
        ...target,
      });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
      if (noted) {
        forget();
        onClose();
        return;
      }
      compare(item);
      const { title, summary, priority, details_md } = item;
      change({ title, summary, priority, details_md, unnoted: item.content_rev });
    } catch (reason) {
      setError(chatErrorMessage(reason));
      if (reason instanceof ApiError) {
        const now = (reason.body as { item?: BacklogItem } | undefined)?.item;
        if (now) compare(now);
        // Deleted before the thread knew about it: creating it again is up to the person.
        else if (reason.status === 404 && unnoted) change({ unnoted: undefined });
      }
    }
    setBusy(false);
  }

  function compare(item: BacklogItem) {
    setSeen(item);
    setView("changes");
  }

  return (
    <Sheet
      open
      onClose={onClose}
      title={seen ? "Actualizar ficha" : "Crear ficha"}
      description={seen ? "Solo cambia su texto y su prioridad." : `Se añade al backlog de ${thread.repo}.`}
      footer={
        <>
          {saved ? (
            <Discard draft={draft} onClose={onClose} disabled={busy} />
          ) : (
            <Button variant="ghost" onClick={onClose} disabled={busy}>
              {onlyNote ? "Cerrar" : "Cancelar"}
            </Button>
          )}
          <Button
            variant="primary"
            busy={busy}
            disabled={(same && !onlyNote) || settling || !fields.title.trim()}
            onClick={() => void save()}
          >
            {onlyNote ? "Reintentar" : seen ? "Guardar cambios" : "Crear ficha"}
          </Button>
        </>
      }
    >
      <div className="flex min-w-0 flex-col gap-4 px-4 py-4 lg:px-6">
        {alert && (
          <p role="alert" className="text-dense text-signal-fail lg:text-meta">
            {alert}
          </p>
        )}
        {moved && !alert && (
          <p role="status" className="text-dense text-signal-attention lg:text-meta">
            La ficha cambió después de esta propuesta. Comprueba que no se pierde nada, o pide otra.
          </p>
        )}
        {seen && (
          <Segmented
            label="Ver"
            value={view}
            onChange={setView}
            options={[
              { value: "changes", label: "Cambios" },
              { value: "edit", label: "Editar" },
            ]}
            className="self-start"
          />
        )}
        {view === "changes" ? (
          same ? (
            !onlyNote && <p className="text-body text-text-secondary lg:text-dense">La propuesta no cambia nada.</p>
          ) : (
            <Changes lines={lines} />
          )
        ) : (
          <Fields reviewed={reviewed} change={change} disabled={busy}>
            {!seen && (
              <SelectField
                label="Fase (opcional)"
                value={parent}
                onChange={(event) => change({ parent_id: event.target.value })}
                placeholder="Ninguna"
                options={options.map((item) => ({ value: item.item_id, label: item.title }))}
                error={phases.error ? "No se pudieron cargar las fases." : null}
                disabled={busy || settling}
              />
            )}
          </Fields>
        )}
      </div>
    </Sheet>
  );
}

function Fields({
  reviewed,
  change,
  disabled,
  children,
}: {
  reviewed: Reviewed;
  change: (fields: Partial<Reviewed>) => void;
  disabled: boolean;
  children: ReactNode;
}) {
  return (
    <>
      <TextField
        label="Título"
        value={reviewed.title}
        onChange={(event) => change({ title: event.target.value })}
        error={reviewed.title.trim() ? null : "La ficha necesita un título."}
        disabled={disabled}
      />
      <TextArea
        label="Resumen"
        rows={2}
        value={reviewed.summary}
        onChange={(event) => change({ summary: event.target.value })}
        disabled={disabled}
      />
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <SelectField
          label="Prioridad"
          value={reviewed.priority}
          onChange={(event) => change({ priority: event.target.value as BacklogPriority })}
          options={PRIORITIES}
          disabled={disabled}
        />
        {children}
      </div>
      <TextArea
        label="Detalles (Markdown)"
        rows={12}
        value={reviewed.details_md}
        onChange={(event) => change({ details_md: event.target.value })}
        disabled={disabled}
      />
    </>
  );
}

function asText({ title, priority, summary, details_md }: Card): string {
  return `Título: ${title}\nPrioridad: ${priority}\nResumen: ${summary}\n\n${details_md}`;
}

function Changes({ lines }: { lines: DiffLine[] }) {
  const shown = lines.map((_, index) =>
    lines.slice(Math.max(0, index - AROUND), index + AROUND + 1).some(({ type }) => type !== " "),
  );
  const count = (type: DiffLine["type"]) => lines.filter((line) => line.type === type).length;
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <p className="num font-mono text-meta">
        <span className="text-signal-pass">+{count("+")}</span>{" "}
        <span className="text-signal-fail">−{count("-")}</span>
      </p>
      <table
        aria-label="Cambios en la ficha"
        className="block w-full min-w-0 overflow-hidden rounded-control border border-border-strong bg-surface-subtle font-mono text-mono"
      >
        <tbody className="block">
          {lines.map(({ type, text }, index) =>
            shown[index] ? (
              <tr
                key={index}
                className={cn("flex min-w-0", type === "+" && "bg-diff-add-bg", type === "-" && "bg-diff-del-bg")}
              >
                <td
                  className={cn(
                    "w-6 shrink-0 py-0.5 text-center select-none",
                    type === "+" ? "text-signal-pass" : type === "-" ? "text-signal-fail" : "text-text-muted",
                  )}
                >
                  {type === "-" ? "−" : type}
                </td>
                <td className="min-w-0 flex-1 py-0.5 pr-3 break-words whitespace-pre-wrap text-text-primary">{text}</td>
              </tr>
            ) : shown[index - 1] || index === 0 ? (
              <tr key={index} className="flex">
                <td className="px-2 py-0.5 text-text-muted">…</td>
              </tr>
            ) : null,
          )}
        </tbody>
      </table>
    </div>
  );
}
