import { useState } from "react";
import Markdown from "react-markdown";
import { Link, useNavigate } from "react-router";
import type { BacklogItem, MetaResponse } from "@/api/types";
import { labelForStatus, toneForStatus } from "@/domain/status";
import { formatCostUsd, formatRelativeTime, useNowMs } from "@/features/attention/time";
import { useCardThreads, useChatEnabled } from "@/features/chat/api";
import { RetryTaskSheet } from "@/features/task/RetryTaskSheet";
import {
  useBacklogItem,
  useDeleteBacklogItem,
  useDiscussBacklogItem,
} from "@/hooks/useBacklog";
import { Button, ButtonLink } from "@/ui/Button";
import { MetaSep, RowLink, RowList, Section } from "@/ui/Layout";
import { Sheet } from "@/ui/Sheet";
import { EmptyState, QueryState, SkeletonRows, errorMessage } from "@/ui/States";
import { SignalGlyph, SignalLabel } from "@/ui/Status";
import { cn } from "@/ui/cn";
import { BacklogItemSheet } from "./BacklogItemSheet";
import { BacklogLaunchSheet } from "./BacklogLaunchSheet";
import {
  backlogKindLabel,
  backlogStatusLabel,
  backlogTone,
  priorityClass,
} from "./backlogStatus";

export function BacklogDetail({
  itemId,
  allItems,
  meta,
}: {
  itemId: string;
  allItems: BacklogItem[];
  meta?: MetaResponse;
}) {
  const navigate = useNavigate();
  const detailQuery = useBacklogItem(itemId);
  const discussMutation = useDiscussBacklogItem();
  const deleteMutation = useDeleteBacklogItem();
  const now = useNowMs(60_000);

  const [editOpen, setEditOpen] = useState(false);
  const [addChildOpen, setAddChildOpen] = useState(false);
  const [launchOpen, setLaunchOpen] = useState(false);
  const [retryOpen, setRetryOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const phases = allItems.filter((i) => i.kind === "phase");
  const chatEnabled = useChatEnabled() === true;
  const threads = useCardThreads(itemId, chatEnabled).data ?? [];
  const newThread = `/chat/nuevo?ficha=${encodeURIComponent(itemId)}`;

  async function handleDiscuss(targetId: string) {
    setActionError(null);
    try {
      const res = await discussMutation.mutateAsync({ itemId: targetId });
      navigate(`/discovery/${encodeURIComponent(res.session.session_id)}`);
    } catch (err) {
      setActionError(errorMessage(err));
    }
  }

  async function handleConfirmDelete(targetId: string) {
    setActionError(null);
    try {
      await deleteMutation.mutateAsync(targetId);
      setDeleteOpen(false);
      navigate("/backlog");
    } catch (err) {
      setActionError(errorMessage(err));
    }
  }

  return (
    <QueryState
      query={detailQuery}
      isEmpty={(data) => !data?.item}
      loading={<SkeletonRows count={4} label="Cargando detalle de backlog" />}
      empty={
        <EmptyState
          title="Ítem no encontrado"
          description="Selecciona otra idea del backlog o crea una nueva."
        />
      }
      errorTitle="No se pudo cargar el ítem"
    >
      {(data) => {
        const { item, children, linked_task_diagnostics: linkedDiagnostics } = data;
        const canLaunch =
          item.kind === "feature" &&
          !item.task_id &&
          item.discovery_status !== "CONFIRMED" &&
          (item.status === "OPEN" || item.status === "IN_DISCOVERY");
        const canDiscuss = item.discovery_status !== "CONFIRMED";
        const hasRecoverableTask = Boolean(
          item.task_id && (item.task_status === "FAILED" || item.task_status === "CANCELLED"),
        );
        const siblings = item.parent_id
          ? allItems.filter((other) => other.parent_id === item.parent_id)
          : [];
        const parentPhase = item.parent_id
          ? allItems.find((other) => other.item_id === item.parent_id)
          : undefined;
        const doneChildren = children.filter((c) => c.status === "DONE").length;

        return (
          <article aria-label={item.title} className="flex min-w-0 flex-col">
            {/* Item header */}
            <div className="flex min-w-0 flex-col gap-2 border-b border-border-subtle px-4 py-4 lg:px-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <SignalLabel
                    tone={backlogTone(item.status, item.task_status)}
                    active={item.status === "IN_DISCOVERY" || item.task_status === "RUNNING"}
                  >
                    {backlogStatusLabel(item.status)}
                  </SignalLabel>
                  {item.task_status && (
                    <SignalLabel tone={toneForStatus(item.task_status)}>
                      Tarea: {labelForStatus(item.task_status)}
                    </SignalLabel>
                  )}
                  <span className={cn("font-mono text-meta", priorityClass(item.priority))}>
                    {item.priority}
                  </span>
                  <span className="font-mono text-meta uppercase text-text-muted">
                    {backlogKindLabel(item.kind)}
                  </span>
                </div>
                <span className="num text-meta text-text-muted">
                  {formatRelativeTime(item.updated_at, now)}
                </span>
              </div>

              <h2 className="break-words text-title font-semibold tracking-tight text-text-primary">
                {item.title}
              </h2>

              {item.summary && (
                <p className="break-words text-body text-text-secondary lg:text-dense">{item.summary}</p>
              )}

              <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-text-secondary">
                <span>{item.repo_alias}</span>
                {parentPhase && (
                  <>
                    <MetaSep />
                    <span className="min-w-0 max-w-full break-words">
                      Fase:{" "}
                      <Link
                        to={`/backlog/${encodeURIComponent(parentPhase.item_id)}`}
                        className="rounded-control px-1 py-0.5 font-medium text-text-secondary underline underline-offset-2 transition-colors duration-150 ease-kb hover:bg-surface-subtle hover:text-text-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-primary"
                      >
                        {parentPhase.title}
                      </Link>
                    </span>
                  </>
                )}
                {item.source_key && (
                  <>
                    <MetaSep />
                    <span className="min-w-0 break-all font-mono text-text-muted">{item.source_key}</span>
                  </>
                )}
              </div>

              {/* Linked Discovery / Task shortcuts */}
              {(item.discovery_session_id || item.task_id) && (
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  {item.discovery_session_id && (
                    <ButtonLink
                      variant="secondary"
                      size="sm"
                      to={`/discovery/${encodeURIComponent(item.discovery_session_id)}`}
                    >
                      Ver Discovery
                      {item.discovery_status ? ` (${item.discovery_status})` : ""}
                    </ButtonLink>
                  )}
                  {item.task_id && (
                    <ButtonLink
                      variant="secondary"
                      size="sm"
                      to={`/tasks/${encodeURIComponent(item.task_id)}/thread`}
                    >
                      Ver tarea
                      {item.task_status ? ` (${item.task_status})` : ""}
                    </ButtonLink>
                  )}
                </div>
              )}

              {/* Action bar */}
              <div className="flex flex-wrap items-center gap-2 pt-2">
                {item.kind === "feature" ? (
                  <>
                    {hasRecoverableTask && linkedDiagnostics ? (
                      <Button
                        variant="primary"
                        size="sm"
                        onClick={() => setRetryOpen(true)}
                      >
                        Reintentar tarea
                      </Button>
                    ) : canLaunch ? (
                      <Button
                        variant="primary"
                        size="sm"
                        disabled={!canLaunch}
                        onClick={() => setLaunchOpen(true)}
                      >
                        Lanzar a fábrica
                      </Button>
                    ) : null}
                    {canDiscuss && (
                      <Button
                        variant="secondary"
                        size="sm"
                        busy={discussMutation.isPending}
                        onClick={() => void handleDiscuss(item.item_id)}
                      >
                        Discutir en Discovery
                      </Button>
                    )}
                  </>
                ) : (
                  <>
                    {canDiscuss && (
                      <Button
                        variant="primary"
                        size="sm"
                        busy={discussMutation.isPending}
                        onClick={() => void handleDiscuss(item.item_id)}
                      >
                        Discutir y dividir en Discovery
                      </Button>
                    )}
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => setAddChildOpen(true)}
                    >
                      + Añadir spec
                    </Button>
                  </>
                )}
                {chatEnabled && (
                  <ButtonLink size="sm" to={threads.length > 0 ? `/chat/${threads[0].id}` : newThread}>
                    {threads.length > 0 ? "Seguir en el chat" : "Discutir en el chat"}
                  </ButtonLink>
                )}
                <Button variant="secondary" size="sm" onClick={() => setEditOpen(true)}>
                  Editar
                </Button>
                <Button
                  variant="danger"
                  size="sm"
                  onClick={() => {
                    setActionError(null);
                    setDeleteOpen(true);
                  }}
                >
                  Eliminar
                </Button>
              </div>

              {actionError && (
                <p role="alert" className="text-meta text-signal-fail">
                  {actionError}
                </p>
              )}
            </div>

            {hasRecoverableTask && linkedDiagnostics && (
              <div className="flex min-w-0 flex-col gap-2 border-b border-border-subtle px-4 py-4 lg:px-6">
                <p
                  className={cn(
                    "break-words font-mono text-meta font-medium uppercase tracking-wide",
                    item.task_status === "CANCELLED" ? "text-signal-attention" : "text-signal-fail",
                  )}
                >
                  // Diagnóstico recuperable de la tarea ({linkedDiagnostics.task_id})
                </p>
                <p className="break-words text-dense text-text-secondary">
                  {linkedDiagnostics.failure_reason}
                </p>
                <dl className="grid grid-cols-1 gap-y-1 text-meta text-text-secondary sm:grid-cols-2 sm:gap-x-6">
                  <div>
                    <dt className="inline font-mono text-text-muted">Etapa fallida: </dt>
                    <dd className="inline font-mono text-text-primary">
                      {linkedDiagnostics.failed_stage} ({linkedDiagnostics.failure_cause})
                    </dd>
                  </div>
                  <div>
                    <dt className="inline font-mono text-text-muted">Intentos / coste: </dt>
                    <dd className="num inline font-mono text-text-primary">
                      {linkedDiagnostics.total_attempts} · {formatCostUsd(linkedDiagnostics.total_cost_usd)}
                    </dd>
                  </div>
                  <div>
                    <dt className="inline font-mono text-text-muted">Evidencias: </dt>
                    <dd className="break-words inline text-text-primary">
                      {linkedDiagnostics.evidence_summary}
                    </dd>
                  </div>
                  <div>
                    <dt className="inline font-mono text-text-muted">Cambios recuperables: </dt>
                    <dd className="num break-words inline font-mono text-text-primary">
                      {linkedDiagnostics.recoverable_changes.branch_name ?? "sin rama"} ·{" "}
                      {linkedDiagnostics.recoverable_changes.changed_files.length} archivo(s) (
                      {linkedDiagnostics.recoverable_changes.untracked_files.length} sin seguimiento)
                    </dd>
                  </div>
                </dl>
              </div>
            )}

            {/* Markdown details */}
            <div className="border-b border-border-subtle px-4 py-4 lg:px-6">
              <p className="mb-2 font-mono text-meta font-medium uppercase tracking-wide text-text-muted">
                // Especificación y notas
              </p>
              {item.details_md.trim() ? (
                <div
                  className={cn(
                    "min-w-0 space-y-2 text-body text-text-primary break-words lg:text-dense",
                    "[&_h1]:text-title [&_h1]:font-semibold [&_h2]:text-body [&_h2]:font-semibold [&_h3]:font-semibold",
                    "[&_ul]:list-disc [&_ul]:pl-5 [&_ol]:list-decimal [&_ol]:pl-5",
                    "[&_code]:rounded-control [&_code]:bg-surface-subtle [&_code]:px-1 [&_code]:font-mono [&_code]:text-mono",
                    "[&_pre]:overflow-x-auto [&_pre]:rounded-control [&_pre]:border [&_pre]:border-border-strong [&_pre]:bg-surface-subtle [&_pre]:p-3",
                  )}
                >
                  <Markdown>{item.details_md}</Markdown>
                </div>
              ) : (
                <p className="text-dense text-text-muted">
                  Sin detalles en Markdown todavía. Pulsa Editar o Discutir en Discovery.
                </p>
              )}
            </div>

            {threads.length > 0 && (
              <Section
                id="card-threads"
                title="Conversaciones"
                count={threads.length}
                action={
                  <ButtonLink variant="ghost" size="sm" to={newThread}>
                    Empezar otra
                  </ButtonLink>
                }
              >
                <RowList label="Conversaciones">
                  {threads.map((thread) => (
                    <li key={thread.id} className="min-w-0">
                      <RowLink
                        to={`/chat/${thread.id}`}
                        title={thread.title}
                        meta={<span>{thread.agent}</span>}
                        trailing={
                          <span className="num">
                            {formatRelativeTime(new Date(thread.updated_at * 1000).toISOString(), now)}
                          </span>
                        }
                      />
                    </li>
                  ))}
                </RowList>
              </Section>
            )}

            {/* Phase children */}
            {item.kind === "phase" && (
              <Section
                id="phase-children"
                title="Specs de esta fase"
                count={children.length}
                action={
                  <span className="num font-mono text-meta text-text-muted">
                    {doneChildren}/{children.length}
                  </span>
                }
              >
                {children.length === 0 ? (
                  <EmptyState
                    compact
                    title="Sin specs hijas todavía"
                    description="Añade una spec manual o pide a Discovery dividir esta fase."
                  />
                ) : (
                  <RowList label="Specs hijas">
                    {children.map((child) => (
                      <li key={child.item_id} className="min-w-0">
                        <RowLink
                          to={`/backlog/${encodeURIComponent(child.item_id)}`}
                          leading={
                            <SignalGlyph
                              tone={backlogTone(child.status, child.task_status)}
                              active={
                                child.status === "IN_DISCOVERY" ||
                                child.task_status === "RUNNING"
                              }
                            />
                          }
                          title={child.title}
                          meta={
                            <>
                              <span
                                className={cn(
                                  "font-mono uppercase",
                                  priorityClass(child.priority),
                                )}
                              >
                                {child.priority}
                              </span>
                              <MetaSep />
                              <span className="font-mono uppercase">
                                {backlogStatusLabel(child.status)}
                              </span>
                            </>
                          }
                        />
                      </li>
                    ))}
                  </RowList>
                )}
              </Section>
            )}

            <BacklogItemSheet
              open={editOpen}
              onClose={() => setEditOpen(false)}
              meta={meta}
              item={item}
              phases={phases}
            />

            <BacklogItemSheet
              open={addChildOpen}
              onClose={() => setAddChildOpen(false)}
              meta={meta}
              phases={phases}
              defaultRepoAlias={item.repo_alias}
              defaultParentId={item.item_id}
            />

            <BacklogLaunchSheet
              open={launchOpen}
              onClose={() => setLaunchOpen(false)}
              item={item}
              siblings={siblings}
              meta={meta}
              contract={data.contract}
            />

            {item.task_id && linkedDiagnostics && (
              <RetryTaskSheet
                open={retryOpen}
                onClose={() => setRetryOpen(false)}
                taskId={item.task_id}
                diagnostics={linkedDiagnostics}
                meta={meta}
              />
            )}

            <Sheet
              open={deleteOpen}
              onClose={() => setDeleteOpen(false)}
              title="Eliminar ítem de backlog"
              description={
                item.kind === "phase"
                  ? "Se eliminará la fase y todas sus specs hijas."
                  : "Esta acción eliminará el ítem del backlog de forma permanente."
              }
              footer={
                <>
                  <Button
                    variant="ghost"
                    onClick={() => setDeleteOpen(false)}
                    disabled={deleteMutation.isPending}
                  >
                    Cancelar
                  </Button>
                  <Button
                    variant="danger"
                    busy={deleteMutation.isPending}
                    onClick={() => void handleConfirmDelete(item.item_id)}
                  >
                    Confirmar eliminación
                  </Button>
                </>
              }
            >
              <div className="flex flex-col gap-3 px-4 py-4 lg:px-6">
                <p className="text-body text-text-secondary lg:text-dense">
                  ¿Seguro que quieres eliminar{" "}
                  <span className="font-medium text-text-primary">{item.title}</span>?
                </p>
                {actionError && (
                  <p role="alert" className="text-meta text-signal-fail">
                    {actionError}
                  </p>
                )}
              </div>
            </Sheet>
          </article>
        );
      }}
    </QueryState>
  );
}
