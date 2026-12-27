import { useState } from "react";
import type { BotProposal } from "@/api/types";
import { formatRelativeTime, useNowMs } from "@/features/attention/time";
import { useBotProposals, useSettleBotProposal } from "@/hooks/useBots";
import { Button } from "@/ui/Button";
import { MetaSep, RowButton, RowList, Section } from "@/ui/Layout";
import { Sheet } from "@/ui/Sheet";
import { ErrorState, errorMessage } from "@/ui/States";
import { SignalGlyph } from "@/ui/Status";

/** What the connected bots propose. Nothing of it is in the backlog until a person accepts it. */
export function BotProposals({ repo }: { repo?: string }) {
  const query = useBotProposals();
  const settle = useSettleBotProposal();
  const now = useNowMs(60_000);
  const [open, setOpen] = useState<BotProposal | null>(null);

  if (query.isError) {
    return (
      <ErrorState
        title="No se pudieron cargar las propuestas de tus bots"
        error={query.error}
        onRetry={() => void query.refetch()}
      />
    );
  }
  const proposals = (query.data ?? []).filter((each) => !repo || each.repo_alias === repo);
  // Most people have no bots: an empty tray, or its skeleton, would only be in the way.
  if (proposals.length === 0) return null;

  function close() {
    setOpen(null);
    settle.reset();
  }

  function decide(how: "accept" | "discard") {
    if (open) settle.mutate({ proposalId: open.proposal_id, how }, { onSuccess: close });
  }

  return (
    <Section id="bot-proposals" title="Propuestas de tus bots" count={proposals.length} tone="attention">
      <RowList label="Propuestas de tus bots">
        {proposals.map((each) => (
          <li key={each.proposal_id}>
            <RowButton
              leading={<SignalGlyph tone="attention" />}
              title={each.title}
              meta={
                <>
                  <span>{each.bot_name}</span>
                  <MetaSep />
                  <span>{each.repo_alias}</span>
                  <MetaSep />
                  <span className="num">{formatRelativeTime(each.created_at, now)}</span>
                </>
              }
              onClick={() => setOpen(each)}
            />
          </li>
        ))}
      </RowList>

      <Sheet
        open={open !== null}
        onClose={close}
        title="Propuesta"
        description={open ? `${open.bot_name} · ${open.repo_alias}` : undefined}
        footer={
          <>
            <Button variant="danger" disabled={settle.isPending} onClick={() => decide("discard")}>
              Descartar
            </Button>
            <Button variant="primary" busy={settle.isPending} onClick={() => decide("accept")}>
              Añadir al backlog
            </Button>
          </>
        }
      >
        {open && (
          <div className="flex min-w-0 flex-col gap-4 px-4 py-4 lg:px-6">
            <h3 className="text-title font-semibold tracking-tight break-words">{open.title}</h3>
            <TextBlock label="Por qué" text={open.reason} />
            {open.details && <TextBlock label="Detalles" text={open.details} />}
            <p className="text-meta text-text-muted">
              Lo ha escrito el bot y puede venir de una web o un correo. Léelo entero: si lanzas la
              ficha, este texto llega a los agentes que programan.
            </p>
            {settle.isError && (
              <p role="alert" className="text-meta text-signal-fail">
                {errorMessage(settle.error)}
              </p>
            )}
          </div>
        )}
      </Sheet>
    </Section>
  );
}

/** As it is, without rendering Markdown: nothing of what a bot writes may be hidden. */
function TextBlock({ label, text }: { label: string; text: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <h4 className="font-mono text-meta uppercase tracking-wide text-text-muted">{label}</h4>
      <p className="text-body break-words whitespace-pre-wrap text-text-primary lg:text-dense">{text}</p>
    </div>
  );
}
