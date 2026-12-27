import { useQueryClient } from "@tanstack/react-query";
import { ArrowDown } from "lucide-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { ApiError } from "@/api/client";
import { useBacklogItem } from "@/hooks/useBacklog";
import { useTask } from "@/hooks/useTaskDetail";
import { Button, ButtonLink } from "@/ui/Button";
import { EmptyState, ErrorState, SkeletonBar } from "@/ui/States";
import { TelemetryGlyph } from "@/ui/Status";
import { AboutBar, aboutItem, aboutTask } from "./AboutBar";
import { chatKeys, useChatBudget, useChatMeta } from "./api";
import { BudgetNote } from "./Budget";
import { Composer } from "./Composer";
import { DraftSheet } from "./DraftSheet";
import { ChangesSheet } from "./ChangesSheet";
import { ImageSheet } from "./Images";
import { attachUploaded, useImages } from "./images";
import { DoNow } from "./DoNow";
import { MessageRow, UserMessage, Waiting } from "./MessageRow";
import { lastRequest } from "./model";
import { forgetThread, readLocal, writeLocal } from "./localText";
import { ThreadStore } from "./threadStore";
import type { ChatItem, ChatThread, DraftMode } from "./types";
import { useDraft } from "./useDraft";

/** Closer than this to the end counts as reading the end. */
const NEAR_END = 80;

function LoadingThread() {
  return (
    <div role="status" aria-label="Cargando hilo" className="flex flex-col gap-4">
      <SkeletonBar className="ml-auto h-10 w-3/5" />
      <SkeletonBar className="w-full" />
      <SkeletonBar className="w-4/5" />
      <SkeletonBar className="w-2/3" />
    </div>
  );
}

export function ThreadView({
  id,
  onThread,
  onChanged,
}: {
  id: string;
  /** What is known of the open thread right now. Null when it no longer exists. */
  onThread: (thread: ChatThread | null) => void;
  /** The thread changed state, or the connection did: the list may be out of date. */
  onChanged: () => void;
}) {
  const store = useMemo(() => new ThreadStore(id, onChanged), [id, onChanged]);
  const state = useSyncExternalStore(store.subscribe, store.getState);
  const { items, thread, outgoing, phase } = state;
  const [draft, setDraft] = useDraft(id);
  const images = useImages(id);
  const meta = useChatMeta();
  // Unknown until the service says it.
  const agents = thread ? meta.data?.agents : undefined;
  const agent = agents?.find(({ name }) => name === thread?.agent);
  const billed = agent?.billed ?? false;
  const budget = useChatBudget(billed).data;
  const spent = billed && budget?.reason != null;
  const queryClient = useQueryClient();
  const canSee = agents && (agent?.images ?? false);
  const [viewing, setViewing] = useState<string | null>(null);
  const [away, setAway] = useState(false);
  const [changes, setChanges] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const measured = useRef({ first: "", height: 0 });

  useEffect(() => store.start(), [store]);

  const live = state.connection === "live";
  const running = thread?.status === "running";
  useEffect(() => {
    onChanged();
  }, [running, live, onChanged]);

  useEffect(() => {
    if (thread || phase === "gone") onThread(thread);
  }, [thread, phase, onThread]);

  const toEnd = useCallback(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, []);

  // Older messages enter above without moving what is being read.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const first = items[0]?.id ?? "";
    const before = measured.current;
    if (before.first && first !== before.first && !follow.current) {
      el.scrollTop += el.scrollHeight - before.height;
    }
    measured.current = { first, height: el.scrollHeight };
    if (follow.current) toEnd();
  });

  // Fonts, the keyboard or a disclosure also change heights.
  useEffect(() => {
    const observer = new ResizeObserver(() => {
      if (follow.current) toEnd();
    });
    if (content.current) observer.observe(content.current);
    if (scroller.current) observer.observe(scroller.current);
    return () => observer.disconnect();
  }, [toEnd]);

  function onScroll() {
    const el = scroller.current;
    if (!el) return;
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_END;
    follow.current = near;
    setAway(!near);
    if (el.scrollTop < el.clientHeight) void store.older();
  }

  const propose = useCallback(
    (mode: DraftMode) => {
      follow.current = true;
      void store.propose(mode);
    },
    [store],
  );

  const last = items.at(-1);
  const request = lastRequest(items);
  // Each message uses one, and one that was refused may be the news that none is left.
  useEffect(() => {
    if (billed) void queryClient.invalidateQueries({ queryKey: chatKeys.budget });
  }, [billed, request?.id, outgoing?.error, queryClient]);
  const asked = request?.data.draft;
  const text = request?.body;
  const shown = request?.data.images;
  const retry = useCallback(() => {
    follow.current = true;
    if (asked === "create" || asked === "update") void store.propose(asked);
    else if (text || shown) void store.send(text ?? "", shown);
  }, [asked, text, shown, store]);
  const waiting = running && !(last?.status === "open" && (last.kind === "text" || last.kind === "draft"));
  const unfinished = last?.status === "failed" || last?.data.draft === "missing";

  const about = thread?.about;
  const itemId = about && "item_id" in about ? about.item_id : undefined;
  const taskId = about && "task_id" in about ? about.task_id : "";
  const itemQuery = useBacklogItem(itemId);
  const taskQuery = useTask(taskId);
  const failure = itemQuery.error ?? taskQuery.error;
  const gone = failure instanceof ApiError && failure.status === 404;
  const item = itemQuery.data?.item;
  const task = taskQuery.data?.task;
  const subject = item ? aboutItem(item) : task && aboutTask(task);
  // Before the first answer there is nothing to write an item from.
  const answered = items.some((item) => item.kind === "text" || item.kind === "draft");
  const [reviewing, setReviewing] = useState<ChatItem | null>(null);

  if (phase === "gone") {
    const unsent = [outgoing && !outgoing.draft ? outgoing.text : "", draft].filter(Boolean).join("\n\n");
    const unsentImages = [...(outgoing?.images ?? []), ...images.ids];
    const something = unsent !== "" || unsentImages.length > 0;
    return (
      <EmptyState
        title="Este hilo ya no existe"
        description={
          something
            ? "Puede que se borrara desde otra pantalla. Lo que estabas escribiendo sigue aquí."
            : "Puede que se borrara desde aquí o desde otra pantalla."
        }
        action={
          <div className="flex flex-wrap gap-2">
            {something && (
              <ButtonLink
                to="/chat/nuevo"
                variant="primary"
                onClick={() => {
                  writeLocal("draft.new", [readLocal("draft.new"), unsent].filter(Boolean).join("\n\n"));
                  attachUploaded("new", unsentImages);
                  forgetThread(id);
                }}
              >
                Seguir en un hilo nuevo
              </ButtonLink>
            )}
            <ButtonLink to="/chat">Ver los hilos</ButtonLink>
          </div>
        }
      />
    );
  }

  // A backlog item belongs to a repository.
  const canDraft = answered && thread?.repo !== "";

  return (
    <>
      {about && <AboutBar title={about.title} now={gone ? null : subject} />}
      <div className="relative min-h-0 flex-1">
        <div
          ref={scroller}
          onScroll={onScroll}
          className="h-full overflow-x-hidden overscroll-contain [overflow-anchor:none] overflow-y-auto"
        >
          <div ref={content} className="mx-auto max-w-reading px-4 py-4 lg:px-6">
            {phase === "loading" && <LoadingThread />}
            {phase === "error" && (
              <ErrorState title="No se pudo cargar el hilo" error={new Error(state.error ?? "")} onRetry={store.load} />
            )}
            {phase === "ready" && (
              <ul aria-label="Conversación" className="flex min-w-0 flex-col gap-4">
                {items.map((item) => (
                  <MessageRow
                    key={item.id}
                    item={item}
                    onRetry={item === last && unfinished && !running && !outgoing && !spent && (canSee || !shown) ? retry : undefined}
                    onReview={setReviewing}
                    onView={setViewing}
                  />
                ))}
                {outgoing && (
                  <li>
                    <UserMessage text={outgoing.text} images={outgoing.images} faded onView={setViewing} />
                    {outgoing.error && (
                      <div role="alert" className="mt-2 flex flex-col items-end gap-2 text-dense text-signal-fail lg:text-meta">
                        <span>
                          {outgoing.error} {!outgoing.draft && "El mensaje sigue aquí."}
                        </span>
                        <span className="flex gap-2">
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => {
                              const back = store.discard();
                              setDraft([back.text, draft].filter(Boolean).join("\n\n"));
                              attachUploaded(id, back.images);
                            }}
                          >
                            {outgoing.draft ? "Descartar" : "Editar"}
                          </Button>
                          <Button size="sm" disabled={outgoing.images.length > 0 && !canSee} onClick={store.resend}>
                            Reenviar
                          </Button>
                        </span>
                      </div>
                    )}
                  </li>
                )}
                {thread?.schedule && last?.data.reason === "arranged" && !running && !outgoing && (
                  <li>
                    <DoNow id={id} disabled={spent} />
                  </li>
                )}
                {waiting && <Waiting />}
              </ul>
            )}
          </div>
        </div>
        {away && (
          <Button
            size="sm"
            className="absolute bottom-3 left-1/2 -translate-x-1/2"
            onClick={() => {
              follow.current = true;
              toEnd();
            }}
          >
            <ArrowDown aria-hidden="true" className="size-4" strokeWidth={1.5} />
            Ir al final
          </Button>
        )}
      </div>
      {phase === "ready" && !live && (
        <p
          role="status"
          className="flex shrink-0 items-center gap-2 border-t border-border-subtle px-4 py-2 text-meta text-text-muted lg:px-6"
        >
          <TelemetryGlyph live={false} />
          Recuperando la conexión del hilo…
        </p>
      )}
      <Composer
        draft={draft}
        onDraft={setDraft}
        onSend={() => {
          follow.current = true;
          void store.send(draft.trim(), images.ids);
          setDraft("");
          images.remove(...images.ids);
        }}
        onStop={() => void store.cancel()}
        running={running}
        blocked={phase !== "ready" || outgoing !== null || spent}
        autoFocus
        images={images}
        canSee={canSee}
        note={billed && <BudgetNote budget={budget} />}
        onView={setViewing}
        actions={
          (canDraft || thread?.work?.copy) && (
            <>
              {thread?.work?.copy && (
                <Button size="sm" disabled={running} onClick={() => setChanges(true)}>
                  Ver cambios
                </Button>
              )}
              {canDraft && itemId && !gone && (
                <Button size="sm" disabled={running || outgoing !== null || spent} onClick={() => propose("update")}>
                  Actualizar ficha
                </Button>
              )}
              {canDraft && (
                <Button size="sm" disabled={running || outgoing !== null || spent} onClick={() => propose("create")}>
                  {itemId ? "Crear otra ficha" : "Crear ficha"}
                </Button>
              )}
            </>
          )
        }
      />
      {changes && thread && <ChangesSheet thread={thread} onClose={() => setChanges(false)} />}
      <ImageSheet id={viewing} onClose={() => setViewing(null)} />
      {/* Outside the list: a row that scrolls away is not painted, and would take the sheet with it. */}
      {reviewing && thread && (
        <DraftSheet key={reviewing.id} thread={thread} draft={reviewing} onClose={() => setReviewing(null)} />
      )}
    </>
  );
}
