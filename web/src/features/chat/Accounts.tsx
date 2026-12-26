import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { errorMessage } from "@/ui/States";
import { Button, buttonClass } from "@/ui/Button";
import { TextField } from "@/ui/Field";
import { RowButton, RowList } from "@/ui/Layout";
import { Sheet } from "@/ui/Sheet";
import { SignalLabel } from "@/ui/Status";
import { chatApi, chatErrorMessage, chatKeys, useChatAccounts } from "./api";
import type { ChatAccount } from "./types";

/** What connecting gives, in words of who has the account. */
const PLAN: Record<string, string> = {
  claude: "Usa tu suscripción de Claude con su programa oficial.",
  codex: "Usa tu cuenta de ChatGPT con Codex.",
  agy: "Usa tu cuenta de Google con Antigravity.",
};

const names = new Intl.ListFormat("es", { type: "conjunction" });

function summary(accounts: ChatAccount[]): string {
  const connected = accounts.filter((account) => account.connected).map(({ label }) => label);
  if (connected.length === 0) return `Conecta ${new Intl.ListFormat("es", { type: "disjunction" }).format(accounts.map(({ label }) => label))}`;
  return `${connected.length === 1 ? "Conectado" : "Conectados"}: ${names.format(connected)}`;
}

/** The way to the agents of the person. Nothing where none is installed. */
export function Accounts() {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState<string | null>(null);
  const accounts = useChatAccounts(open).data ?? [];
  if (accounts.length === 0) return null;
  const chosen = accounts.find((account) => account.name === name);

  return (
    <>
      <RowList label="Tus cuentas">
        <li className="min-w-0">
          <RowButton title="Tus agentes" meta={summary(accounts)} onClick={() => setOpen(true)} />
        </li>
      </RowList>
      <Sheet
        open={open}
        onClose={() => {
          setOpen(false);
          setName(null);
        }}
        title={chosen ? chosen.label : "Tus agentes"}
      >
        {chosen ? (
          <Account key={chosen.name} account={chosen} onBack={() => setName(null)} />
        ) : (
          <RowList label="Agentes instalados">
            {accounts.map((account) => (
              <li key={account.name} className="min-w-0">
                <RowButton
                  title={account.label}
                  trailing={
                    <SignalLabel tone={account.connected ? "pass" : "idle"}>
                      {account.connected ? "Conectado" : "Sin conectar"}
                    </SignalLabel>
                  }
                  onClick={() => setName(account.name)}
                />
              </li>
            ))}
          </RowList>
        )}
      </Sheet>
    </>
  );
}

function Account({ account, onBack }: { account: ChatAccount; onBack: () => void }) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [leaving, setLeaving] = useState(false);
  const { name, label, connected, attempt } = account;
  const state = attempt?.state;

  // It can be chosen, or not any more: the list of agents has changed.
  useEffect(() => {
    void queryClient.invalidateQueries({ queryKey: chatKeys.meta });
    void queryClient.invalidateQueries({ queryKey: chatKeys.choices });
  }, [queryClient, connected, state]);

  async function run(work: () => Promise<ChatAccount[]>) {
    setBusy(true);
    setError(null);
    try {
      queryClient.setQueryData(chatKeys.accounts, await work());
      setLeaving(false);
    } catch (reason) {
      setError(chatErrorMessage(reason) || errorMessage(reason));
      void queryClient.invalidateQueries({ queryKey: chatKeys.accounts });
    } finally {
      setBusy(false);
    }
  }
  const connect = () => void run(() => chatApi.connect(name));

  const failed = state === "failed" && (
    <p role="alert" className="text-signal-fail">
      {attempt?.detail}
    </p>
  );
  let body;
  if (state === "starting") body = <p role="status">Preparando el enlace de {label}…</p>;
  else if (state === "checking") body = <p role="status">Comprobando el código con {label}…</p>;
  else if (state === "waiting" && attempt) {
    body = <Steps account={account} attempt={attempt} busy={busy} onCode={(code) => void run(() => chatApi.connectCode(name, code))} />;
  } else if (connected) {
    body = (
      <>
        {failed}
        <p role="status">
          {label} está conectado. Elígelo en «Agente» al empezar un hilo. Cada mensaje gasta cuota de tu cuenta.
        </p>
        {leaving ? (
          <>
            <p>Se borra tu cuenta de {label} del servidor. Los hilos se conservan, pero no podrás seguirlos hasta conectarla otra vez.</p>
            <div className="flex flex-wrap gap-2">
              <Button variant="danger" busy={busy} onClick={() => void run(() => chatApi.disconnect(name))}>
                Sí, desconectar
              </Button>
              <Button onClick={() => setLeaving(false)}>Cancelar</Button>
            </div>
          </>
        ) : (
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => setLeaving(true)}>Desconectar</Button>
            <Button busy={busy} onClick={connect}>
              Conectar otra cuenta
            </Button>
          </div>
        )}
      </>
    );
  } else {
    body = (
      <>
        {failed || (
          <p>{PLAN[name]} Se hace una vez: la cuenta queda en tu servidor, separada de la que usa la fábrica.</p>
        )}
        <div>
          <Button variant="primary" busy={busy} onClick={connect}>
            {failed ? "Empezar otra vez" : `Conectar ${label}`}
          </Button>
        </div>
      </>
    );
  }
  const trying = state === "starting" || state === "waiting" || state === "checking";

  return (
    <div className="flex flex-col gap-4 px-4 py-4 text-body text-text-secondary lg:px-6 lg:text-dense">
      {body}
      {error && (
        <p role="alert" className="text-signal-fail">
          {error}
        </p>
      )}
      <div>
        {trying ? (
          <Button variant="ghost" disabled={busy} onClick={() => void run(() => chatApi.connectStop(name))}>
            Cancelar
          </Button>
        ) : (
          <Button variant="ghost" onClick={onBack}>
            Ver todos
          </Button>
        )}
      </div>
    </div>
  );
}

function Steps({
  account: { label },
  attempt,
  busy,
  onCode,
}: {
  account: ChatAccount;
  attempt: NonNullable<ChatAccount["attempt"]>;
  busy: boolean;
  onCode: (code: string) => void;
}) {
  const [code, setCode] = useState("");
  const [copied, setCopied] = useState(false);
  const page = (
    <a href={attempt.url} target="_blank" rel="noopener noreferrer" className={buttonClass(attempt.asks && code ? "secondary" : "primary")}>
      Abrir la página de {label}
    </a>
  );

  if (!attempt.asks) {
    return (
      <>
        <p>Abre la página, entra en tu cuenta y escribe este código. Aquí se verá solo cuando termine.</p>
        <div className="flex flex-wrap items-center gap-3">
          <code className="font-mono text-title text-text-primary select-all">{attempt.code}</code>
          <Button
            size="sm"
            onClick={() => void navigator.clipboard?.writeText(attempt.code).then(() => setCopied(true), () => undefined)}
          >
            {copied ? "Copiado" : "Copiar"}
          </Button>
        </div>
        <div>{page}</div>
      </>
    );
  }
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        if (code.trim()) onCode(code.trim());
      }}
    >
      <p>1. Abre la página, entra en tu cuenta y acepta. Al final te enseñará un código: cópialo.</p>
      <div>{page}</div>
      <TextField
        label="2. Pega aquí el código"
        value={code}
        onChange={(event) => setCode(event.target.value)}
        autoComplete="off"
        autoCapitalize="none"
        autoCorrect="off"
        spellCheck={false}
      />
      <div>
        <Button type="submit" variant={code ? "primary" : "secondary"} busy={busy} disabled={!code.trim()}>
          Conectar
        </Button>
      </div>
    </form>
  );
}
