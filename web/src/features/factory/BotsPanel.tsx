import { useState } from "react";
import type { Bot, BotGrant, BotLevel, CreatedBot } from "@/api/types";
import { formatRelativeTime, useNowMs } from "@/features/attention/time";
import { useBots, useCreateBot, useRevokeBot, useUpdateBot } from "@/hooks/useBots";
import { useMeta } from "@/hooks/useMeta";
import { Button } from "@/ui/Button";
import { SelectField, TextField } from "@/ui/Field";
import { MetaSep, RowButton, RowList } from "@/ui/Layout";
import { Sheet } from "@/ui/Sheet";
import { EmptyState, QueryState, SkeletonRows, errorMessage } from "@/ui/States";

const LEVELS: readonly { value: BotLevel | ""; label: string }[] = [
  { value: "", label: "Sin acceso" },
  { value: "read", label: "Consultar" },
  { value: "propose", label: "Proponer" },
  { value: "launch", label: "Lanzar" },
  { value: "direct", label: "Dirigir" },
];
const LEVEL_HINT: Record<BotLevel, string> = {
  read: "Ve las tareas y el backlog.",
  propose: "Además, deja propuestas que tú aceptas o descartas.",
  launch: "Además, añade fichas y las lanza. Gasta tus modelos. Tú apruebas el resultado.",
  direct:
    "Control operativo total en este proyecto: backlog, tareas, diffs, decisiones y aprobaciones (con confirmación extra al fusionar).",
};
const OUTCOME = { ok: "hecho", refused: "rechazado", error: "falló" } as const;

type Draft = Record<string, BotGrant>;

export function BotsPanel() {
  const query = useBots();
  const now = useNowMs(60_000);
  const [editing, setEditing] = useState<Bot | "new" | null>(null);

  return (
    <>
      <QueryState
        query={query}
        isEmpty={(data) => data.bots.length === 0}
        loading={<SkeletonRows count={2} label="Cargando bots" />}
        errorTitle="No se pudieron cargar tus bots"
        empty={
          <EmptyState
            compact
            title="Ningún bot conectado"
            description="Conecta tu agente personal, como Muse, para que consulte la fábrica, proponga fichas o las lance."
            action={
              <Button size="sm" onClick={() => setEditing("new")}>
                Conectar un bot
              </Button>
            }
          />
        }
      >
        {(data) => (
          <>
            <RowList label="Bots conectados">
              {data.bots.map((bot) => (
                <li key={bot.bot_id}>
                  <RowButton
                    title={bot.name}
                    meta={
                      <>
                        <span>{describeGrants(bot.grants)}</span>
                        <MetaSep />
                        <span className="num">
                          {bot.last_used_at
                            ? `usado ${formatRelativeTime(bot.last_used_at, now)}`
                            : "sin usar"}
                        </span>
                      </>
                    }
                    onClick={() => setEditing(bot)}
                  />
                </li>
              ))}
            </RowList>
            <div className="border-b border-border-subtle px-4 py-3 lg:px-6">
              <Button size="sm" onClick={() => setEditing("new")}>
                Conectar otro bot
              </Button>
            </div>
          </>
        )}
      </QueryState>

      {editing !== null && (
        <BotSheet bot={editing === "new" ? null : editing} now={now} onClose={() => setEditing(null)} />
      )}
    </>
  );
}

function describeGrants(grants: BotGrant[]): string {
  if (grants.length === 0) return "sin acceso a ningún proyecto";
  return grants
    .map((g) => `${g.repo_alias}: ${LEVELS.find((each) => each.value === g.level)?.label.toLowerCase()}`)
    .join(", ");
}

function BotSheet({ bot, now, onClose }: { bot: Bot | null; now: number; onClose: () => void }) {
  const meta = useMeta();
  const repos = meta.data?.repos ?? [];
  const create = useCreateBot();
  const update = useUpdateBot();
  const revoke = useRevokeBot();
  const [name, setName] = useState(bot?.name ?? "");
  const [draft, setDraft] = useState<Draft>(() =>
    Object.fromEntries((bot?.grants ?? []).map((g) => [g.repo_alias, g])),
  );
  const [created, setCreated] = useState<CreatedBot | null>(null);
  const [asking, setAsking] = useState(false);

  // A project that was removed from kband cannot be sent back.
  const grants = Object.values(draft).filter((g) => repos.some((r) => r.alias === g.repo_alias));
  const hasDirect = grants.some((g) => g.level === "direct");
  const busy = create.isPending || update.isPending || revoke.isPending;
  const failed = create.error ?? update.error ?? revoke.error;

  function change(alias: string, part: Partial<BotGrant> | null) {
    setDraft((before) => {
      const { [alias]: current, ...others } = before;
      if (part === null) return others;
      const base = current ?? { repo_alias: alias, level: "read", daily_proposals: 5, daily_launches: 2 };
      return { ...others, [alias]: { ...base, ...part } };
    });
  }

  function save() {
    if (bot) update.mutate({ botId: bot.bot_id, name, grants }, { onSuccess: onClose });
    else create.mutate({ name, grants }, { onSuccess: setCreated });
  }

  if (created) return <Connect created={created} onClose={onClose} />;

  return (
    <Sheet
      open
      onClose={onClose}
      title={bot ? bot.name : "Conectar un bot"}
      footer={
        <Button
          variant="primary"
          busy={busy}
          // Without the projects, saving would take every permission away.
          disabled={!meta.data || !name.trim() || (!bot && grants.length === 0)}
          onClick={save}
        >
          {bot ? "Guardar" : "Crear clave"}
        </Button>
      }
    >
      <form
        className="flex min-w-0 flex-col gap-5 px-4 py-4 lg:px-6"
        onSubmit={(event) => event.preventDefault()}
      >
        <TextField
          label="Nombre"
          value={name}
          maxLength={40}
          placeholder="Muse"
          hint="Aparece en las fichas que proponga."
          onChange={(event) => setName(event.target.value)}
        />
        {!meta.data && (
          <p role="status" className="text-meta text-text-secondary">
            {meta.isError ? "No se pudieron cargar tus proyectos. Cierra y vuelve a abrir." : "Cargando tus proyectos…"}
          </p>
        )}
        {repos.map(({ alias }) => {
          const grant = draft[alias];
          return (
            <fieldset key={alias} className="flex min-w-0 flex-col gap-3 border-t border-border-subtle pt-4">
              <legend className="sr-only">{alias}</legend>
              <SelectField
                label={alias}
                options={LEVELS}
                value={grant?.level ?? ""}
                hint={grant ? LEVEL_HINT[grant.level] : "No sabrá que existe."}
                onChange={(event) => {
                  const level = event.target.value as BotLevel | "";
                  change(alias, level ? { level } : null);
                }}
              />
              {grant && (grant.level === "propose" || grant.level === "launch") && (
                <div className="grid grid-cols-2 gap-3">
                  <Limit
                    label="Propuestas al día"
                    of={alias}
                    most={50}
                    value={grant.daily_proposals}
                    onChange={(daily_proposals) => change(alias, { daily_proposals })}
                  />
                  {grant.level === "launch" && (
                    <Limit
                      label="Lanzamientos al día"
                      of={alias}
                      most={20}
                      value={grant.daily_launches}
                      onChange={(daily_launches) => change(alias, { daily_launches })}
                    />
                  )}
                </div>
              )}
            </fieldset>
          );
        })}
        <p className="border-t border-border-subtle pt-4 text-meta text-text-muted">
          {hasDirect
            ? "Lo que un bot consulta sale hacia su proveedor: títulos, resúmenes y estados. Con «Dirigir», el proveedor del agente puede recibir código y el contenido de los diffs de los proyectos con «Dirigir»; además, el bot puede operar la fábrica, aprobar y fusionar. Fusionar o aprobar tareas de alto riesgo requiere confirmación extra fuera de banda."
            : "Lo que un bot consulta sale hacia su proveedor: títulos, resúmenes y estados, nunca código. Ningún bot puede aprobar ni fusionar."}
        </p>
        {failed && (
          <p role="alert" className="text-meta text-signal-fail">
            {errorMessage(failed)}
          </p>
        )}
        {bot && (
          <>
            <Activity bot={bot} now={now} />
            <div className="flex flex-wrap items-center gap-2 border-t border-border-subtle pt-4">
              {asking ? (
                <>
                  <p className="w-full text-dense text-text-secondary">
                    Su clave dejará de funcionar ya. Para volver a conectarlo hará falta otra.
                  </p>
                  <Button
                    variant="danger"
                    busy={busy}
                    onClick={() => revoke.mutate(bot.bot_id, { onSuccess: onClose })}
                  >
                    Sí, retirar
                  </Button>
                  <Button onClick={() => setAsking(false)}>No</Button>
                </>
              ) : (
                <Button variant="danger" onClick={() => setAsking(true)}>
                  Retirar acceso
                </Button>
              )}
            </div>
          </>
        )}
      </form>
    </Sheet>
  );
}

function Limit({
  label,
  of,
  most,
  value,
  onChange,
}: {
  label: string;
  of: string;
  most: number;
  value: number;
  onChange: (value: number) => void;
}) {
  return (
    <SelectField
      label={label}
      aria-label={`${label} en ${of}`}
      value={String(value)}
      // The one it has is always there, also if it was set in another way.
      options={[...new Set([1, 2, 3, 5, 10, 20, most, value])]
        .filter((n) => n <= most)
        .sort((a, b) => a - b)
        .map((n) => ({ value: String(n), label: String(n) }))}
      onChange={(event) => onChange(Number(event.target.value))}
    />
  );
}

function Activity({ bot, now }: { bot: Bot; now: number }) {
  return (
    <div className="flex min-w-0 flex-col gap-1 border-t border-border-subtle pt-4">
      <h3 className="font-mono text-meta uppercase tracking-wide text-text-muted">Últimas llamadas</h3>
      {bot.recent_calls.length === 0 ? (
        <p className="text-meta text-text-secondary">Todavía ninguna.</p>
      ) : (
        <ul className="flex flex-col gap-1">
          {bot.recent_calls.map((call, index) => (
            <li key={index} className="font-mono text-meta break-words text-text-secondary">
              <span className="num">{formatRelativeTime(call.at, now)}</span> · {call.tool}
              {call.repo_alias && ` · ${call.repo_alias}`} · {OUTCOME[call.outcome]}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** The only time that the key can be seen. */
function Connect({ created, onClose }: { created: CreatedBot; onClose: () => void }) {
  const url = `${window.location.origin}${created.mcp_path}`;
  const request =
    `Crea un conector MCP llamado "kband" para este servidor remoto: ${url}. Usa Streamable HTTP. ` +
    'La autenticación es una clave en la cabecera Authorization, con el formato "Bearer CLAVE". ' +
    "Pídemela en tu almacén seguro de credenciales, no en este chat. " +
    "Después enséñame las herramientas que ofrece.";
  return (
    <Sheet
      open
      onClose={onClose}
      title={`Conecta ${created.bot.name}`}
      footer={
        <Button variant="primary" onClick={onClose}>
          Ya la he guardado
        </Button>
      }
    >
      <div className="flex min-w-0 flex-col gap-5 px-4 py-4 lg:px-6">
        <Copyable
          label="1. Clave"
          text={created.key}
          note="Solo se enseña esta vez. Pégala en el almacén de credenciales del bot, nunca en su chat."
        />
        <Copyable label="2. Dirección" text={url} note="Es un servidor MCP por Streamable HTTP." />
        <Copyable
          label="3. Mensaje para tu bot"
          text={request}
          note="Pégalo en su chat. No lleva la clave."
        />
      </div>
    </Sheet>
  );
}

function Copyable({ label, text, note }: { label: string; text: string; note: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-dense font-medium text-text-primary">{label}</h3>
        <Button
          size="sm"
          aria-label={`Copiar: ${label.slice(3)}`}
          onClick={() =>
            void navigator.clipboard?.writeText(text).then(() => setCopied(true), () => undefined)
          }
        >
          {copied ? "Copiado" : "Copiar"}
        </Button>
      </div>
      <p className="rounded-control border border-border-strong bg-surface-subtle px-3 py-2 font-mono text-meta break-all select-all">
        {text}
      </p>
      <p className="text-meta text-text-muted">{note}</p>
    </div>
  );
}
