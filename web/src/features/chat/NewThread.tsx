import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import type { BacklogItem, TaskRecord } from "@/api/types";
import { useBacklogItem } from "@/hooks/useBacklog";
import { resolveRepoAlias, useMeta } from "@/hooks/useMeta";
import { useTask } from "@/hooks/useTaskDetail";
import { SelectField } from "@/ui/Field";
import { RowButton, RowList } from "@/ui/Layout";
import { EmptyState, QueryState, SkeletonBar } from "@/ui/States";
import { AboutBar, aboutItem, aboutTask } from "./AboutBar";
import { chatApi, chatErrorMessage, chatKeys, useChatAccounts, useChatBudget, useChatChoices, useChatMeta } from "./api";
import { Choices, stillOffered, withChoice } from "./Choices";
import { RepeatField } from "./Repeat";
import { WorkField } from "./WorkField";
import { Accounts } from "./Accounts";
import { BudgetNote } from "./Budget";
import { Composer } from "./Composer";
import { ImageSheet } from "./Images";
import { useImages } from "./images";
import type { ChatMeta, ChatRepeat, ChatThread, NewChatThread } from "./types";
import { readLocal, writeLocal } from "./localText";
import { useDraft } from "./useDraft";

interface Attempt {
  agent: string;
  repo: string;
  text: string;
  images: string[];
  client_id: string;
  options: Record<string, string>;
  works: boolean;
  schedule?: ChatRepeat;
}

function lastAttempt(place: string): Partial<Attempt> {
  try {
    return (JSON.parse(readLocal(`attempt.${place}`)) as Partial<Attempt> | null) ?? {};
  } catch {
    return {};
  }
}

/** What a thread is opened to talk about, and how to open it. */
interface Topic {
  id: string;
  subject: ReturnType<typeof aboutItem>;
  repo: string;
  heading: string;
  hint: string;
  /** What a person usually wants. They can change it. */
  question: string;
  open: (body: Omit<NewChatThread, "repo">) => Promise<ChatThread>;
}

const cardTopic = (item: BacklogItem): Topic => ({
  id: item.item_id,
  subject: aboutItem(item),
  repo: item.repo_alias,
  heading: "Hablemos de esta ficha",
  hint: "El agente la conoce y lee el código. Tú decides qué se guarda en ella.",
  question: "Quiero revisar esta ficha antes de lanzarla. ¿Qué falta por decidir o aclarar?",
  open: (body) => chatApi.discuss(item.item_id, body),
});

const ABOUT_TASK: Partial<Record<string, string>> = {
  FAILED: "¿Por qué se detuvo esta tarea y qué me recomiendas hacer?",
  AWAITING_APPROVAL: "¿Qué tengo que decidir en esta tarea? Explícame las opciones y cuál elegirías.",
  COMPLETED: "¿Qué ha cambiado con esta tarea?",
  CANCELLED: "¿Qué quedó hecho en esta tarea antes de cancelarla?",
};

const taskTopic = (task: TaskRecord, repo: string): Topic => ({
  id: task.task_id,
  subject: aboutTask(task),
  repo,
  heading: "Hablemos de esta tarea",
  hint: "El agente conoce su historial, su error y sus cambios. No puede reintentarla ni aprobarla.",
  question: ABOUT_TASK[task.status] ?? "¿Cómo va esta tarea y qué le falta?",
  open: (body) => chatApi.discussTask(task.task_id, body),
});

/** What a thread about no repository says that it is about. */
const GENERAL = "";

/** One tap, and the answer comes from what kband knows right now. */
const QUICK = ["¿Cómo va todo?", "¿Qué hago ahora?", "¿Qué se ha detenido y por qué?"];

const ABOUT_REPO =
  "El agente sabe cómo van tus proyectos, lee el código y busca en la web. Solo puede cambiar el código si tú se lo permites, y en una copia.";
const ABOUT_NOTHING = "Pregunta lo que quieras. El agente busca en la web y no ve tus proyectos.";

export function NewThread() {
  const [params] = useSearchParams();
  const itemId = params.get("ficha");
  const taskId = params.get("tarea");
  if (itemId) return <AboutItem itemId={itemId} />;
  if (taskId) return <AboutTask taskId={taskId} />;
  return <Ready />;
}

function AboutItem({ itemId }: { itemId: string }) {
  return (
    <QueryState
      query={useBacklogItem(itemId)}
      isEmpty={({ item }) => !item}
      loading={<Preparing />}
      empty={<EmptyState title="La ficha ya no existe" />}
      errorTitle="No se pudo cargar la ficha"
    >
      {({ item }) => <Ready key={item.item_id} topic={cardTopic(item)} />}
    </QueryState>
  );
}

function AboutTask({ taskId }: { taskId: string }) {
  const meta = useMeta();
  const task = useTask(taskId);
  // Until its repository has a name nobody knows whether the chat can read it.
  if (meta.isPending) return <Preparing />;
  return (
    <QueryState
      query={task}
      isEmpty={() => false}
      loading={<Preparing />}
      empty={null}
      errorTitle="No se pudo cargar la tarea"
    >
      {({ task }) => (
        <Ready key={task.task_id} topic={taskTopic(task, resolveRepoAlias(task.repo_path, meta.data?.repos))} />
      )}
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

function Ready({ topic }: { topic?: Topic }) {
  const meta = useChatMeta();
  const canConnect = (useChatAccounts(false).data ?? []).length > 0 && meta.data?.agents.length === 0;
  return (
    <QueryState
      query={meta}
      isEmpty={({ agents, repos, general }) => agents.length === 0 || (repos.length === 0 && !general)}
      loading={<Preparing />}
      empty={
        <>
          <EmptyState
            title="No hay ningún agente disponible"
            description={
              canConnect
                ? "Conecta uno de los tuyos para empezar."
                : "Instala opencode en el servidor y reinicia el servicio de chat."
            }
          />
          <Accounts />
        </>
      }
      errorTitle="No se pudo preparar el chat"
    >
      {(data) =>
        topic && !data.repos.includes(topic.repo) ? (
          <EmptyState
            title={`El chat no tiene acceso al repositorio ${topic.repo}`}
            description="Añádelo al servicio de chat para hablar de esto."
          />
        ) : (
          <NewThreadForm meta={data} topic={topic} />
        )
      }
    </QueryState>
  );
}

function NewThreadForm({ meta, topic }: { meta: ChatMeta; topic?: Topic }) {
  const place = topic ? `new.${topic.id}` : "new";
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [before] = useState(() => lastAttempt(place));
  const [wanted, setAgent] = useState(
    () => (meta.agents.find(({ name }) => name === before.agent) ?? meta.agents[0]).name,
  );
  const places = meta.general ? [...meta.repos, GENERAL] : meta.repos;
  const [repo, setRepo] = useState(
    () => topic?.repo ?? places.find((name) => name === before.repo) ?? places[0],
  );
  const [draft, setDraft] = useDraft(place, topic?.question);
  const images = useImages(place);
  // The one that was chosen may have been disconnected meanwhile.
  const chosen = meta.agents.find(({ name }) => name === wanted) ?? meta.agents[0];
  const agent = chosen.name;
  const [picked, setPicked] = useState<Record<string, string>>(() => before.options ?? {});
  const choices = useChatChoices(agent, picked.model);
  const options = stillOffered(picked, choices.data);
  // It is asked for each time: nobody should find an agent working without having said so.
  const [wantsWork, setWork] = useState(false);
  const canWork = (chosen.works ?? false) && repo !== GENERAL;
  const [repeat, setRepeat] = useState<ChatRepeat | null>(null);
  const schedule = meta.schedules ? repeat : null;
  const works = wantsWork && canWork && !schedule;
  // What was chosen the last time cannot be sent until it is known to go on being offered.
  const waiting = choices.isLoading && Object.keys(picked).length > 0;
  const billed = chosen.billed ?? false;
  const budget = useChatBudget(billed).data;
  const spent = billed && budget?.reason != null;
  const [viewing, setViewing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function start(text: string, shown: string[] = []) {
    const last = lastAttempt(place);
    // The same message again keeps its id, even after a reload: if it did arrive, it is one thread.
    const seen = (last.images ?? []).join() === shown.join();
    const alike = JSON.stringify([last.options ?? {}, last.works ?? false, last.schedule ?? null]) === JSON.stringify([options, works, schedule]);
    const same = last.agent === agent && last.repo === repo && last.text === text && seen && alike && last.client_id;
    const attempt = { agent, repo, text, images: shown, options, works, ...(schedule && { schedule }), client_id: same || crypto.randomUUID() };
    writeLocal(`attempt.${place}`, JSON.stringify(attempt));
    setBusy(true);
    setError(null);
    try {
      const thread = topic
        ? await topic.open({ agent, text, images: shown, options, works, ...(schedule && { schedule }), client_id: attempt.client_id })
        : await chatApi.create(attempt);
      // A quick question leaves alone what was being written.
      if (text === draft.trim()) setDraft("");
      // And what was attached meanwhile.
      if (shown.length > 0) images.remove(...shown);
      // The next one starts with the same choices.
      writeLocal(`attempt.${place}`, topic ? "" : JSON.stringify({ agent, repo, options }));
      void queryClient.invalidateQueries({ queryKey: chatKeys.threads });
      navigate(`/chat/${thread.id}`, { replace: true });
    } catch (reason) {
      if (!draft.trim()) setDraft(text);
      setError(chatErrorMessage(reason));
      // Asking for the list again takes an expired session to the login page.
      void queryClient.invalidateQueries({ queryKey: chatKeys.threads });
      if (billed) void queryClient.invalidateQueries({ queryKey: chatKeys.budget });
      setBusy(false);
    }
  }

  return (
    <>
      {topic && <AboutBar title={topic.subject.title} now={topic.subject} />}
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-reading">
          <EmptyState
            title={topic?.heading ?? (repo === GENERAL ? "¿En qué te ayudo?" : "¿Qué quieres saber?")}
            description={topic?.hint ?? (repo === GENERAL ? ABOUT_NOTHING : ABOUT_REPO)}
          />
          {!topic && repo !== GENERAL && !schedule && (
            <RowList label="Preguntas rápidas">
              {QUICK.map((question) => (
                <li key={question} className="min-w-0">
                  <RowButton title={question} disabled={busy || spent || waiting} onClick={() => void start(question)} />
                </li>
              ))}
            </RowList>
          )}
          <div className="flex flex-col gap-4 px-4 py-4 lg:px-6">
            {!topic && places.length > 1 ? (
              <SelectField
                label="Repositorio"
                value={repo}
                onChange={(event) => setRepo(event.target.value)}
                options={places.map((name) => ({ value: name, label: name || "Ninguno · chat general" }))}
                disabled={busy}
              />
            ) : (
              repo !== GENERAL && <p className="text-dense text-text-secondary lg:text-meta">Repositorio: {repo}</p>
            )}
            {meta.agents.length > 1 && (
              <SelectField
                label="Agente"
                value={agent}
                onChange={(event) => {
                  setAgent(event.target.value);
                  setPicked({});
                }}
                options={meta.agents.map(({ name, label, billed }) => ({ value: name, label: billed ? `${label} · tu cuenta` : label }))}
                disabled={busy}
              />
            )}
            <Choices
              query={choices}
              chosen={waiting ? picked : options}
              onChoose={(id, value) => setPicked(withChoice(picked, id, value))}
              disabled={busy}
            />
            {canWork && !schedule && <WorkField works={works} onChange={setWork} disabled={busy} />}
            {meta.schedules && !works && (
              <RepeatField
                repeat={schedule}
                onChange={setRepeat}
                disabled={busy}
                hint={`${meta.waits ? "Se hará a esa hora, y al enviarlo podrás hacerla ya." : "La primera vez, en cuanto lo envíes."} Solo lee y te avisa al terminar.${billed ? " Cada vez gasta de tu cuenta." : ""}`}
              />
            )}
            {error && (
              <p role="alert" className="text-dense text-signal-fail lg:text-meta">
                {error} El mensaje sigue aquí: puedes enviarlo otra vez.
              </p>
            )}
          </div>
          <Accounts />
        </div>
      </div>
      <Composer
        draft={draft}
        onDraft={setDraft}
        onSend={() => void start(draft.trim(), images.ids)}
        onStop={() => undefined}
        running={false}
        blocked={busy || spent || waiting || schedule?.at === "" || (schedule !== null && !draft.trim())}
        autoFocus
        images={images}
        canSee={chosen.images ?? false}
        note={billed && <BudgetNote budget={budget} />}
        onView={setViewing}
      />
      <ImageSheet id={viewing} onClose={() => setViewing(null)} />
    </>
  );
}
