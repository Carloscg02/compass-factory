import { useState, type FormEvent, type KeyboardEvent } from "react";
import Markdown from "react-markdown";
import { ApiError } from "@/api/client";
import type { BacklogItem, BacklogSplitProposal, MetaResponse } from "@/api/types";
import { formatCostUsd, formatRelativeTime, useNowMs } from "@/features/attention/time";
import { withRepoWorkflows } from "@/features/factory/workflowRoles";
import { useBacklogItems } from "@/hooks/useBacklog";
import {
  useApplyDiscoverySplit,
  useDiscardDiscoverySession,
  useDiscoverySession,
  useSaveDiscoveryToBacklog,
  useSendDiscoveryMessage,
} from "@/hooks/useDiscovery";
import { useDiscoveryThinking } from "@/realtime/RealtimeProvider";
import { Button, ButtonLink } from "@/ui/Button";
import { Disclosure } from "@/ui/Disclosure";
import { SelectField } from "@/ui/Field";
import { MetaSep, Section } from "@/ui/Layout";
import { Sheet } from "@/ui/Sheet";
import { EmptyState, QueryState, SkeletonRows, errorMessage } from "@/ui/States";
import { SignalLabel } from "@/ui/Status";
import { cn } from "@/ui/cn";
import { LaunchSheet } from "./LaunchSheet";
import { discoveryLabel, discoveryTone } from "./discoveryStatus";

export function SessionChat({
  sessionId,
  meta,
}: {
  sessionId: string;
  meta?: MetaResponse;
}) {
  const sessionQuery = useDiscoverySession(sessionId);
  const sendMutation = useSendDiscoveryMessage(sessionId);
  const discardMutation = useDiscardDiscoverySession(sessionId);
  const saveBacklogMutation = useSaveDiscoveryToBacklog(sessionId);
  const applySplitMutation = useApplyDiscoverySplit(sessionId);
  const backlogItemsQuery = useBacklogItems({
    repo: sessionQuery.data?.repo_alias || undefined,
    kind: "phase",
  });
  const now = useNowMs(60_000);

  const [draft, setDraft] = useState("");
  const [sendError, setSendError] = useState<string | null>(null);
  const [discardError, setDiscardError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savedItemId, setSavedItemId] = useState<string | null>(null);
  const [excludedSplitIdx, setExcludedSplitIdx] = useState<Set<number>>(() => new Set());
  const [selectedPhaseId, setSelectedPhaseId] = useState("");
  const [splitError, setSplitError] = useState<string | null>(null);
  const [splitResult, setSplitResult] = useState<{ phase: BacklogItem; count: number } | null>(null);
  const [briefOpen, setBriefOpen] = useState(true);
  const [launchOpen, setLaunchOpen] = useState(false);
  const [discardOpen, setDiscardOpen] = useState(false);

  const sseThinking = useDiscoveryThinking(sessionId);
  const isThinking = sendMutation.isPending || sseThinking;

  async function submitMessage() {
    const cleaned = draft.trim();
    if (!cleaned || isThinking) return;
    setSendError(null);
    try {
      await sendMutation.mutateAsync(cleaned);
      setDraft("");
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setSendError("Hay un turno en curso en esta sesión");
      } else {
        setSendError(errorMessage(err));
      }
    }
  }

  function handleFormSubmit(event: FormEvent) {
    event.preventDefault();
    void submitMessage();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submitMessage();
    }
  }

  async function handleConfirmDiscard() {
    setDiscardError(null);
    try {
      await discardMutation.mutateAsync();
      setDiscardOpen(false);
    } catch (err) {
      setDiscardError(errorMessage(err));
    }
  }

  async function handleSaveToBacklog() {
    setSaveError(null);
    try {
      const res = await saveBacklogMutation.mutateAsync({});
      setSavedItemId(res.item.item_id);
    } catch (err) {
      setSaveError(errorMessage(err));
    }
  }

  function toggleSplitProposal(index: number) {
    setExcludedSplitIdx((prev) => {
      const next = new Set(prev);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });
  }

  async function handleApplySplit(
    proposals: BacklogSplitProposal[],
    phaseItemId?: string | null,
  ) {
    if (proposals.length === 0) return;
    setSplitError(null);
    try {
      const res = await applySplitMutation.mutateAsync({
        phase_item_id: phaseItemId || undefined,
        proposals,
      });
      setSplitResult({ phase: res.phase, count: res.items.length });
    } catch (err) {
      setSplitError(errorMessage(err));
    }
  }

  return (
    <QueryState
      query={sessionQuery}
      isEmpty={(session) => !session}
      loading={<SkeletonRows count={4} label="Cargando conversación de Discovery" />}
      empty={
        <EmptyState
          title="Sesión no encontrada"
          description="Selecciona otra sesión de la lista o inicia una nueva."
        />
      }
      errorTitle="No se pudo cargar la sesión"
    >
      {(session) => {
        const repoPhases = (backlogItemsQuery.data ?? []).filter((i) => i.kind === "phase");
        const isPhaseSession =
          session.backlog_item_kind === "phase" ||
          Boolean(
            session.backlog_item_id &&
              repoPhases.some((phase) => phase.item_id === session.backlog_item_id),
          );

        return (
        <div className="flex min-w-0 flex-col">
          {/* Session header */}
          <div className="flex min-w-0 flex-col gap-1 border-b border-border-subtle px-4 py-3 lg:px-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <SignalLabel tone={discoveryTone(session.status)}>
                {discoveryLabel(session.status)}
              </SignalLabel>
              <span className="num text-meta text-text-muted">
                {formatRelativeTime(session.updated_at, now)}
              </span>
            </div>
            <p className="break-words text-body font-medium text-text-primary lg:text-dense">
              {session.initial_idea}
            </p>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-text-secondary">
              <span>{session.repo_alias}</span>
              <MetaSep />
              <span className="num font-mono">{session.turns.length} turnos</span>
              {session.total_cost_usd > 0 && (
                <>
                  <MetaSep />
                  <span className="num font-mono">{formatCostUsd(session.total_cost_usd)}</span>
                </>
              )}
              {session.backlog_item_id && (
                <>
                  <MetaSep />
                  <ButtonLink
                    variant="ghost"
                    size="sm"
                    to={`/backlog/${encodeURIComponent(session.backlog_item_id)}`}
                    className="h-auto min-h-0 px-1 py-0 text-meta underline"
                  >
                    Backlog
                  </ButtonLink>
                </>
              )}
            </div>
          </div>

          {/* Latest brief preview */}
          {session.latest_brief && (
            <div className="border-b border-border-subtle px-4 py-2.5 lg:px-6">
              <Disclosure
                summary="Brief actual"
                open={briefOpen}
                onOpenChange={setBriefOpen}
              >
                <div className="mt-2 rounded-control border border-border-strong bg-surface-subtle px-3 py-2 text-dense text-text-secondary whitespace-pre-wrap break-words">
                  {session.latest_brief}
                </div>
              </Disclosure>
            </div>
          )}

          {/* Conversation turns on continuous surface */}
          <div className="flex min-w-0 flex-col gap-4 px-4 py-4 lg:px-6">
            {session.turns.length === 0 ? (
              <p className="text-dense text-text-muted">Aún no hay mensajes en esta sesión.</p>
            ) : (
              session.turns.map((turn, index) =>
                turn.role === "user" ? (
                  <div
                    key={`${turn.created_at}-${index}`}
                    data-role="user"
                    className="ml-auto max-w-[85%] rounded-control border border-border-subtle bg-surface-subtle px-3.5 py-2.5 text-body text-text-primary whitespace-pre-wrap break-words lg:text-dense"
                  >
                    {turn.content}
                  </div>
                ) : (
                  <div
                    key={`${turn.created_at}-${index}`}
                    data-role="assistant"
                    className={cn(
                      "min-w-0 space-y-2 text-body text-text-primary break-words lg:text-dense",
                      "[&_ul]:list-disc [&_ul]:pl-5 [&_ol]:list-decimal [&_ol]:pl-5",
                      "[&_code]:rounded-control [&_code]:bg-surface-subtle [&_code]:px-1 [&_code]:font-mono [&_code]:text-mono",
                      "[&_pre]:overflow-x-auto [&_pre]:rounded-control [&_pre]:border [&_pre]:border-border-strong [&_pre]:bg-surface-subtle [&_pre]:p-3",
                    )}
                  >
                    <Markdown>{turn.content}</Markdown>
                  </div>
                ),
              )
            )}

            {session.status === "ACTIVE" && !isThinking && !isPhaseSession &&
              !session.latest_split?.length && session.has_contract_draft === false && (
                <p role="status" className="text-dense text-signal-attention">
                  Discovery aún no ha preparado un contrato. Puedes pedírselo en este hilo.
                </p>
              )}

            {isThinking && (
              <div role="status" aria-live="polite" className="py-1">
                <SignalLabel tone="running" active>
                  Pensando…
                </SignalLabel>
              </div>
            )}
          </div>

          {/* Proposed split section */}
          {session.latest_split && session.latest_split.length > 0 && (() => {
            const selectedProposals = session.latest_split.filter(
              (_p, idx) => !excludedSplitIdx.has(idx),
            );
            const effectivePhaseId =
              session.backlog_item_id || selectedPhaseId || repoPhases[0]?.item_id || "";

            return (
              <Section
                id="discovery-split"
                title="PROPUESTA DE DESGLOSE"
                count={session.latest_split.length}
                tone="attention"
              >
                <div className="flex flex-col divide-y divide-border-subtle border-b border-border-subtle">
                  {session.latest_split.map((proposal, idx) => {
                    const checked = !excludedSplitIdx.has(idx);
                    return (
                      <label
                        key={`${proposal.title}-${idx}`}
                        className="flex min-h-12 cursor-pointer items-start gap-3 px-4 py-3 transition-colors duration-150 ease-kb hover:bg-surface-subtle lg:px-6"
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleSplitProposal(idx)}
                          className="mt-1 size-4 shrink-0 accent-accent-primary"
                        />
                        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                          <span className="flex flex-wrap items-center gap-2">
                            <span className="font-mono text-meta font-semibold text-text-secondary">
                              {proposal.priority}
                            </span>
                            <span className="text-body font-medium text-text-primary lg:text-dense">
                              {proposal.title}
                            </span>
                          </span>
                          {proposal.summary && (
                            <span className="text-meta text-text-secondary">
                              {proposal.summary}
                            </span>
                          )}
                          {proposal.criteria && proposal.criteria.length > 0 && (
                            <span className="wrap-anywhere text-meta text-text-muted">
                              Conserva {proposal.criteria.join(", ")}
                            </span>
                          )}
                          {proposal.allowed && proposal.allowed.length > 0 && (
                            <span className="wrap-anywhere text-meta text-text-muted">
                              Solo cambia {proposal.allowed.join(", ")}
                            </span>
                          )}
                        </span>
                      </label>
                    );
                  })}
                </div>

                <div className="flex flex-col gap-3 border-b border-border-subtle px-4 py-3 lg:px-6">
                  {!session.backlog_item_id && repoPhases.length > 0 && (
                    <SelectField
                      label="Fase destino"
                      value={effectivePhaseId}
                      onChange={(event) => setSelectedPhaseId(event.target.value)}
                      options={repoPhases.map((p) => ({ value: p.item_id, label: p.title }))}
                      disabled={applySplitMutation.isPending}
                    />
                  )}

                  {session.backlog_item_kind === "feature" && !splitResult && (
                    <p className="text-meta text-text-secondary">
                      Las partes sustituyen a la ficha original, que queda archivada. Heredan sus
                      límites y preguntas, y cada una se confirma al lanzarla.
                    </p>
                  )}

                  {splitError && (
                    <p role="alert" className="text-meta text-signal-fail">
                      {splitError}
                    </p>
                  )}

                  {splitResult && (
                    <div className="flex flex-wrap items-center justify-between gap-2 text-meta text-text-secondary">
                      <span className="num">
                        {splitResult.count} specs creadas en Backlog.
                        {splitResult.phase.kind === "feature" && " La ficha original queda archivada."}
                      </span>
                      <ButtonLink
                        variant="secondary"
                        size="sm"
                        to={`/backlog/${encodeURIComponent(splitResult.phase.item_id)}`}
                      >
                        {splitResult.phase.kind === "feature" ? "Ver ficha original" : "Ver fase en Backlog"}
                      </ButtonLink>
                    </div>
                  )}

                  <div className="flex justify-end">
                    <Button
                      variant="secondary"
                      size="sm"
                      busy={applySplitMutation.isPending}
                      disabled={selectedProposals.length === 0 || !effectivePhaseId}
                      onClick={() =>
                        void handleApplySplit(
                          selectedProposals,
                          session.backlog_item_id ? null : effectivePhaseId,
                        )
                      }
                    >
                      {`Crear ${selectedProposals.length} specs en Backlog`}
                    </Button>
                  </div>
                </div>
              </Section>
            );
          })()}

          {/* Bottom bar */}
          {session.status === "ACTIVE" ? (
            <div className="sticky bottom-tabbar z-10 border-t border-border-subtle bg-surface px-4 py-3 lg:bottom-0 lg:px-6">
              <form onSubmit={handleFormSubmit} className="flex flex-col gap-2">
                {sendError && (
                  <p role="alert" className="text-meta text-signal-fail">
                    {sendError}
                  </p>
                )}
                <div className="flex items-end gap-2">
                  <textarea
                    aria-label="Mensaje de Discovery"
                    value={draft}
                    onChange={(event) => setDraft(event.target.value)}
                    onKeyDown={handleKeyDown}
                    placeholder="Escribe una respuesta o refinamiento…"
                    rows={2}
                    disabled={sendMutation.isPending}
                    className="min-h-touch min-w-0 flex-1 resize-y rounded-control border border-border-strong bg-surface-subtle px-3 py-2 text-body text-text-primary placeholder:text-text-muted transition-colors duration-150 ease-kb hover:border-text-muted focus:border-accent-primary focus:outline-none disabled:opacity-50 lg:text-dense"
                  />
                  <Button
                    type="submit"
                    variant="secondary"
                    busy={sendMutation.isPending}
                    disabled={!draft.trim() || isThinking}
                  >
                    Enviar
                  </Button>
                </div>
                {saveError && (
                  <p role="alert" className="text-meta text-signal-fail">
                    {saveError}
                  </p>
                )}
                {savedItemId && (
                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border-subtle pt-2 text-meta text-text-secondary">
                    <span>Guardado en Backlog.</span>
                    <ButtonLink
                      variant="secondary"
                      size="sm"
                      to={`/backlog/${encodeURIComponent(savedItemId)}`}
                    >
                      Ver en Backlog
                    </ButtonLink>
                  </div>
                )}
                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => {
                      setDiscardError(null);
                      setDiscardOpen(true);
                    }}
                    disabled={discardMutation.isPending}
                  >
                    Descartar
                  </Button>
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      variant="secondary"
                      size="sm"
                      busy={saveBacklogMutation.isPending}
                      onClick={() => void handleSaveToBacklog()}
                    >
                      Guardar en Backlog
                    </Button>
                    {isPhaseSession ? (
                      <span className="text-meta text-text-muted">
                        Las fases se dividen en specs hijas.
                      </span>
                    ) : (
                      <Button
                        variant="primary"
                        size="sm"
                        onClick={() => setLaunchOpen(true)}
                      >
                        Lanzar a fábrica
                      </Button>
                    )}
                  </div>
                </div>
              </form>

              {!isPhaseSession && (
                <LaunchSheet
                  open={launchOpen}
                  onClose={() => setLaunchOpen(false)}
                  sessionId={session.session_id}
                  meta={withRepoWorkflows(meta, session.repo_alias)}
                />
              )}

              <Sheet
                open={discardOpen}
                onClose={() => setDiscardOpen(false)}
                title="Descartar sesión"
                description="Esta acción cerrará la conversación sin crear una tarea."
                footer={
                  <>
                    <Button
                      variant="ghost"
                      onClick={() => setDiscardOpen(false)}
                      disabled={discardMutation.isPending}
                    >
                      Cancelar
                    </Button>
                    <Button
                      variant="danger"
                      busy={discardMutation.isPending}
                      onClick={() => void handleConfirmDiscard()}
                    >
                      Confirmar descarte
                    </Button>
                  </>
                }
              >
                <div className="flex flex-col gap-3 px-4 py-4 lg:px-6">
                  <p className="text-body text-text-secondary lg:text-dense">
                    ¿Seguro que quieres descartar la sesión{" "}
                    <span className="font-medium text-text-primary">{session.initial_idea}</span>?
                  </p>
                  {discardError && (
                    <p role="alert" className="text-meta text-signal-fail">
                      {discardError}
                    </p>
                  )}
                </div>
              </Sheet>
            </div>
          ) : session.status === "CONFIRMED" && session.created_task_id ? (
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border-subtle px-4 py-3 lg:px-6">
              <p className="text-dense text-text-secondary">
                Sesión confirmada y enviada a la fábrica.
              </p>
              <ButtonLink
                variant="primary"
                size="sm"
                to={`/tasks/${encodeURIComponent(session.created_task_id)}/thread`}
              >
                Ver tarea
              </ButtonLink>
            </div>
          ) : session.status === "CONFIRMED" ? (
            <div className="border-t border-border-subtle px-4 py-3 lg:px-6">
              <p className="text-dense text-text-muted">Sesión confirmada sin tarea asociada.</p>
            </div>
          ) : (
            <div className="border-t border-border-subtle px-4 py-3 lg:px-6">
              <p className="text-dense text-text-muted">Sesión descartada.</p>
            </div>
          )}
        </div>
        );
      }}
    </QueryState>
  );
}
