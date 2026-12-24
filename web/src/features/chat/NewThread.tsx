import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import type { BacklogItem } from "@/api/types";
import { useBacklogItem } from "@/hooks/useBacklog";
import { SelectField } from "@/ui/Field";
import { EmptyState, QueryState, SkeletonBar } from "@/ui/States";
import { AboutBar } from "./AboutBar";
import { chatApi, chatErrorMessage, chatKeys, useChatMeta } from "./api";
import { Composer } from "./Composer";
import type { ChatMeta } from "./types";
import { readLocal, writeLocal } from "./localText";
import { useDraft } from "./useDraft";

interface Attempt {
  agent: string;
  repo: string;
  text: string;
  client_id: string;
}

function lastAttempt(place: string): Partial<Attempt> {
  try {
    return (JSON.parse(readLocal(`attempt.${place}`)) as Partial<Attempt> | null) ?? {};
  } catch {
    return {};
  }
}

/** What a person usually wants when opening an item to talk about it. They can change it. */
const REVIEW = "Quiero revisar esta ficha antes de lanzarla. ¿Qué falta por decidir o aclarar?";

export function NewThread() {
  const [params] = useSearchParams();
  const itemId = params.get("ficha") ?? undefined;
  const about = useBacklogItem(itemId);
  if (!itemId) return <Ready />;
  return (
    <QueryState
      query={about}
      isEmpty={({ item }) => !item}
      loading={<Preparing />}
      empty={<EmptyState title="La ficha ya no existe" />}
      errorTitle="No se pudo cargar la ficha"
    >
      {({ item }) => <Ready key={item.item_id} about={item} />}
    </QueryState>
  );
}

function Preparing() {
  return (
    <div role="status" aria-label="Preparando el chat" className="flex flex-col gap-4 px-4 py-6 lg:px-6">
      <SkeletonBar className="w-3/5" />
      <SkeletonBar className="w-2/5" />
    </div>
  );
}

function Ready({ about }: { about?: BacklogItem }) {
  const meta = useChatMeta();
  return (
    <QueryState
      query={meta}
      isEmpty={({ agents, repos }) => agents.length === 0 || repos.length === 0}
      loading={<Preparing />}
      empty={
        <EmptyState
          title="No hay ningún agente disponible"
          description="Instala opencode en el servidor y reinicia el servicio de chat."
        />
      }
      errorTitle="No se pudo preparar el chat"
    >
      {(data) =>
        about && !data.repos.includes(about.repo_alias) ? (
          <EmptyState
            title={`El chat no tiene acceso al repositorio ${about.repo_alias}`}
            description="Añádelo al servicio de chat para hablar de esta ficha."
          />
        ) : (
          <NewThreadForm meta={data} about={about} />
        )
      }
    </QueryState>
  );
}

function NewThreadForm({ meta, about }: { meta: ChatMeta; about?: BacklogItem }) {
  const place = about ? `new.${about.item_id}` : "new";
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [before] = useState(() => lastAttempt(place));
  const [agent, setAgent] = useState(
    () => (meta.agents.find(({ name }) => name === before.agent) ?? meta.agents[0]).name,
  );
  const [repo, setRepo] = useState(
    () => about?.repo_alias ?? meta.repos.find((name) => name === before.repo) ?? meta.repos[0],
  );
  const [draft, setDraft] = useDraft(place, about && REVIEW);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function start() {
    const text = draft.trim();
    const last = lastAttempt(place);
    // The same message again keeps its id, even after a reload: if it did arrive, it is one thread.
    const same = last.agent === agent && last.repo === repo && last.text === text && last.client_id;
    const attempt = { agent, repo, text, client_id: same || crypto.randomUUID() };
    writeLocal(`attempt.${place}`, JSON.stringify(attempt));
    setBusy(true);
    setError(null);
    try {
      const thread = about
        ? await chatApi.discuss(about.item_id, { agent, text, client_id: attempt.client_id })
        : await chatApi.create(attempt);
      setDraft("");
      writeLocal(`attempt.${place}`, "");
      void queryClient.invalidateQueries({ queryKey: chatKeys.threads });
      navigate(`/chat/${thread.id}`, { replace: true });
    } catch (reason) {
      setError(chatErrorMessage(reason));
      // Asking for the list again takes an expired session to the login page.
      void queryClient.invalidateQueries({ queryKey: chatKeys.threads });
      setBusy(false);
    }
  }

  return (
    <>
      {about && <AboutBar title={about.title} item={about} />}
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-reading">
          <EmptyState
            title={about ? "Hablemos de esta ficha" : "¿Qué quieres saber?"}
            description={
              about
                ? "El agente la conoce y lee el código. Tú decides qué se guarda en ella."
                : "El agente lee el código y responde. No puede modificar nada."
            }
          />
          <div className="flex flex-col gap-4 px-4 py-4 lg:px-6">
            {!about && meta.repos.length > 1 ? (
              <SelectField
                label="Repositorio"
                value={repo}
                onChange={(event) => setRepo(event.target.value)}
                options={meta.repos.map((name) => ({ value: name, label: name }))}
                disabled={busy}
              />
            ) : (
              <p className="text-dense text-text-secondary lg:text-meta">Repositorio: {repo}</p>
            )}
            {meta.agents.length > 1 && (
              <SelectField
                label="Agente"
                value={agent}
                onChange={(event) => setAgent(event.target.value)}
                options={meta.agents.map(({ name, label }) => ({ value: name, label }))}
                disabled={busy}
              />
            )}
            {error && (
              <p role="alert" className="text-dense text-signal-fail lg:text-meta">
                {error} El mensaje sigue aquí: puedes enviarlo otra vez.
              </p>
            )}
          </div>
        </div>
      </div>
      <Composer
        draft={draft}
        onDraft={setDraft}
        onSend={() => void start()}
        onStop={() => undefined}
        running={false}
        blocked={busy}
        autoFocus
      />
    </>
  );
}
