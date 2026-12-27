import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError } from "@/api/client";
import { Button } from "@/ui/Button";
import { TextArea, TextField, Toggle } from "@/ui/Field";
import { Sheet } from "@/ui/Sheet";
import { chatApi, chatErrorMessage, chatKeys, useChatChoices, useChatMeta } from "./api";
import { Choices, stillOffered, withChoice } from "./Choices";
import { DoNow } from "./DoNow";
import { RepeatField } from "./Repeat";
import { nextLabel } from "./schedule";
import { WorkField } from "./WorkField";
import { forgetThread } from "./localText";
import type { ChatRepeat, ChatThread } from "./types";

const MAX_TITLE = 80;

/** Rename or delete the open thread, or choose who answers in it. */
export function ThreadOptions({
  thread,
  onClose,
  onRenamed,
  onDeleted,
}: {
  thread: ChatThread;
  onClose: () => void;
  onRenamed: (thread: ChatThread) => void;
  onDeleted: () => void;
}) {
  const queryClient = useQueryClient();
  const refresh = () => queryClient.invalidateQueries({ queryKey: chatKeys.threads });
  // Another screen may rename it meanwhile: only what was changed here is saved.
  const [before] = useState(thread.title);
  const [title, setTitle] = useState(before);
  const [confirming, setConfirming] = useState(false);
  const [picked, setPicked] = useState<Record<string, string>>({});
  const chosen = { ...thread.options, ...picked };
  const choices = useChatChoices(thread.agent, chosen.model);
  // Another model may not have the effort that was picked before.
  const changes = Object.keys(picked).length > 0 ? stillOffered(picked, choices.data) : {};
  const changed = Object.keys(changes).length > 0;
  const waiting = Object.keys(picked).length > 0 && choices.isLoading;
  const meta = useChatMeta().data;
  const canWork = meta?.agents.find(({ name: known }) => known === thread.agent)?.works ?? false;
  const planned = thread.schedule ?? null;
  const [repeat, setRepeat] = useState<ChatRepeat | null>(planned);
  const [errand, setErrand] = useState(planned?.text ?? "");
  const [paused, setPaused] = useState(planned?.paused ?? false);
  const wantedPlan = repeat && {
    every: repeat.every,
    at: repeat.at,
    day: repeat.day,
    zone: repeat.zone,
    text: errand.trim(),
    paused,
  };
  const keys = ["every", "at", "day", "zone", "text", "paused"] as const;
  const replanned = wantedPlan ? !planned || keys.some((key) => wantedPlan[key] !== planned[key]) : planned !== null;
  const incomplete = wantedPlan !== null && (!wantedPlan.text || !wantedPlan.at);
  // There is no code in a thread about no repository, and what repeats only reads.
  const canChange = canWork && thread.repo !== "" && !thread.work && !repeat;
  const [wantsWork, setWork] = useState(false);
  const works = wantsWork && canChange;
  const name = title.trim();
  const running = thread.status === "running";

  const rename = useMutation({
    mutationFn: async () => {
      let saved = thread;
      if (name !== before) saved = await chatApi.rename(thread.id, name);
      // First: one that repeats cannot be let to change code.
      if (replanned) {
        saved = await (wantedPlan ? chatApi.repeat(thread.id, wantedPlan) : chatApi.repeatNoMore(thread.id));
      }
      if (works) saved = await chatApi.letWork(thread.id);
      if (changed) {
        saved = await chatApi.choose(thread.id, changes).catch((error: unknown) => {
          void queryClient.invalidateQueries({ queryKey: chatKeys.choices });
          throw error;
        });
      }
      return saved;
    },
    onSuccess: (renamed) => {
      onRenamed(renamed);
      void refresh();
      onClose();
    },
  });
  const remove = useMutation({
    mutationFn: () =>
      chatApi.remove(thread.id).catch((error: unknown) => {
        // Already gone: a repeated tap, or another screen was faster.
        if (!(error instanceof ApiError && error.status === 404)) throw error;
      }),
    onSuccess: () => {
      forgetThread(thread.id);
      onDeleted();
      void refresh();
    },
  });

  if (confirming) {
    return (
      <Sheet
        open
        onClose={() => setConfirming(false)}
        title="¿Borrar este hilo?"
        footer={
          <>
            <Button autoFocus onClick={() => setConfirming(false)}>
              Cancelar
            </Button>
            <Button variant="danger" busy={remove.isPending} disabled={running} onClick={() => remove.mutate()}>
              Borrar
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-3 px-4 py-4 text-body lg:px-6 lg:text-dense">
          <p className="font-medium break-words">{thread.title}</p>
          <p className="text-text-secondary">
            Se borran sus mensajes y lo que el agente guarda de él. No se puede deshacer. Las fichas que guardaste desde
            aquí siguen en el backlog.{planned && " Deja de repetirse."}
          </p>
          {running && <p className="text-text-secondary">Está respondiendo: detén la respuesta para poder borrarlo.</p>}
          {remove.error && (
            <p role="alert" className="text-signal-fail">
              {chatErrorMessage(remove.error)}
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
      title="Opciones del hilo"
      footer={
        <>
          <Button variant="danger" className="mr-auto" onClick={() => setConfirming(true)}>
            Borrar hilo
          </Button>
          <Button form="thread-name" type="submit" variant="primary" busy={rename.isPending} disabled={!name || waiting || incomplete}>
            Guardar
          </Button>
        </>
      }
    >
      <form
        id="thread-name"
        className="flex flex-col gap-4 px-4 py-4 lg:px-6"
        onSubmit={(event) => {
          event.preventDefault();
          if (name === before && !changed && !works && !replanned) onClose();
          else if (name && !incomplete) rename.mutate();
        }}
      >
        <TextField
          label="Nombre"
          value={title}
          maxLength={MAX_TITLE}
          onChange={(event) => setTitle(event.target.value)}
        />
        <Choices
          query={choices}
          chosen={{ ...thread.options, ...(waiting ? picked : changes) }}
          saved={thread.options}
          onChoose={(id, value) => setPicked(withChoice(picked, id, value))}
          disabled={rename.isPending}
        />
        {canChange && (
          <WorkField works={works} onChange={setWork} disabled={rename.isPending || running} />
        )}
        {meta?.schedules && !thread.work && !works && (
          <>
            <RepeatField
              repeat={repeat}
              onChange={setRepeat}
              disabled={rename.isPending}
              hint={planned && !replanned ? nextLabel(planned) : "Solo lee y te avisa al terminar."}
            />
            {repeat && (
              <>
                <TextArea
                  label="Qué hacer cada vez"
                  value={errand}
                  maxLength={20_000}
                  onChange={(event) => setErrand(event.target.value)}
                  disabled={rename.isPending}
                />
                <Toggle label="En pausa" checked={paused} onChange={setPaused} disabled={rename.isPending} />
                {/* It does what is saved, and closes this: nothing may be left to save. */}
                {meta.waits && planned && !replanned && name === before && Object.keys(picked).length === 0 && (
                  <DoNow id={thread.id} disabled={running || rename.isPending} onDone={onClose} />
                )}
              </>
            )}
          </>
        )}
        {rename.error && (
          <p role="alert" className="text-dense text-signal-fail lg:text-meta">
            {chatErrorMessage(rename.error)}
          </p>
        )}
        {running && changed && (
          <p className="text-dense text-text-secondary lg:text-meta">Se usará a partir de tu próximo mensaje.</p>
        )}
      </form>
    </Sheet>
  );
}
