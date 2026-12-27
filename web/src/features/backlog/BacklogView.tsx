import { useState } from "react";
import { ArrowLeft, Download, Plus } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router";
import type { BacklogImportConflict } from "@/api/types";
import { useBacklogItems, useImportBacklogMarkdown } from "@/hooks/useBacklog";
import { useMeta } from "@/hooks/useMeta";
import { ViewHeader } from "@/shell/AppShell";
import { Button, IconButton } from "@/ui/Button";
import { Segmented, type SegmentedOption } from "@/ui/Segmented";
import { EmptyState, QueryState, SkeletonRows, errorMessage } from "@/ui/States";
import { SignalLabel } from "@/ui/Status";
import { cn } from "@/ui/cn";
import { BacklogDetail } from "./BacklogDetail";
import { BacklogItemSheet } from "./BacklogItemSheet";
import { BotProposals } from "./BotProposals";
import { BacklogList, type BacklogStatusFilter, matchesStatusFilter } from "./BacklogList";

const STATUS_OPTIONS: readonly SegmentedOption<BacklogStatusFilter>[] = [
  { value: "open", label: "Abiertas" },
  { value: "in_progress", label: "En curso" },
  { value: "done", label: "Hechas" },
  { value: "all", label: "Todas" },
];

export function BacklogView() {
  const params = useParams<{ itemId?: string; "*"?: string }>();
  const navigate = useNavigate();
  const metaQuery = useMeta();

  const [repoFilter, setRepoFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<BacklogStatusFilter>("all");
  const [newOpen, setNewOpen] = useState(false);
  const [importNotice, setImportNotice] = useState<string | null>(null);
  const [importConflicts, setImportConflicts] = useState<BacklogImportConflict[]>([]);
  const [importError, setImportError] = useState<string | null>(null);

  const backlogQuery = useBacklogItems({
    repo: repoFilter || undefined,
  });
  const importMutation = useImportBacklogMarkdown();

  const rawId = params.itemId ?? params["*"]?.split("/")[0];
  const itemId = rawId && rawId.length > 0 ? decodeURIComponent(rawId) : undefined;

  const meta = metaQuery.data;
  const repos = meta?.repos ?? [];
  const allItems = backlogQuery.data ?? [];
  const phases = allItems.filter((item) => item.kind === "phase");

  async function handleImport() {
    if (!repoFilter) return;
    setImportNotice(null);
    setImportConflicts([]);
    setImportError(null);
    try {
      const report = await importMutation.mutateAsync({ repo_alias: repoFilter });
      const conflicts = report.conflicts ?? [];
      const conflictedCount = report.conflicted ?? conflicts.length;
      const parts = [
        `${report.created} creados`,
        ...(typeof report.updated === "number" ? [`${report.updated} actualizados`] : []),
        `${report.skipped_existing} existentes`,
        ...(conflictedCount > 0 ? [`${conflictedCount} con conflicto`] : []),
      ];
      setImportNotice(`Importación (${report.repo_alias}): ${parts.join(", ")}.`);
      setImportConflicts(conflicts);
    } catch (err) {
      setImportError(errorMessage(err));
    }
  }

  return (
    <>
      <ViewHeader
        title="Backlog"
        leading={
          itemId ? (
            <IconButton
              label="Volver al backlog"
              onClick={() => navigate("/backlog")}
              className="lg:hidden"
            >
              <ArrowLeft aria-hidden="true" className="size-5" strokeWidth={1.5} />
            </IconButton>
          ) : undefined
        }
        actions={
          <div className={cn("flex items-center gap-2", itemId && "hidden lg:flex")}>
            <Button variant="secondary" size="sm" onClick={() => setNewOpen(true)}>
              <Plus aria-hidden="true" className="size-4" strokeWidth={1.5} />
              Nueva idea
            </Button>
          </div>
        }
      />

      {/* Filter bar */}
      <div
        className={cn(
          "flex-wrap items-center justify-between gap-2 border-b border-border-subtle px-4 py-2.5 lg:px-6",
          itemId ? "hidden lg:flex" : "flex",
        )}
      >
        <Segmented
          label="Filtrar por estado"
          size="sm"
          value={statusFilter}
          onChange={setStatusFilter}
          options={STATUS_OPTIONS}
        />

        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <select
            aria-label="Filtrar por repositorio"
            value={repoFilter}
            onChange={(event) => {
              setRepoFilter(event.target.value);
              setImportNotice(null);
              setImportConflicts([]);
              setImportError(null);
            }}
            className="min-h-9 rounded-control border border-border-strong bg-surface-subtle px-2.5 text-meta text-text-primary lg:min-h-7"
          >
            <option value="">Todos los repos</option>
            {repos.map((repo) => (
              <option key={repo.alias} value={repo.alias}>
                {repo.alias}
              </option>
            ))}
          </select>
          {repoFilter && (
            <Button
              variant="secondary"
              size="sm"
              busy={importMutation.isPending}
              onClick={() => void handleImport()}
            >
              <Download aria-hidden="true" className="size-4" strokeWidth={1.5} />
              Importar backlog.md
            </Button>
          )}
        </div>
      </div>

      {(importNotice || importError) && (
        <div className="flex min-w-0 flex-col gap-2 border-b border-border-subtle bg-surface-subtle px-4 py-2 text-meta lg:px-6">
          {importNotice && <p className="break-words text-text-secondary">{importNotice}</p>}
          {importConflicts.length > 0 && (
            <div role="status" className="flex min-w-0 flex-col gap-1">
              <SignalLabel tone="attention" className="min-w-0 max-w-full break-words">
                <span className="num">{importConflicts.length}</span> ficha(s) con conflicto (se conserva kband)
              </SignalLabel>
              <ul className="flex min-w-0 flex-col gap-1 pl-1">
                {importConflicts.map((conflict) => (
                  <li key={conflict.item_id} className="min-w-0 break-words text-text-secondary">
                    <Link
                      to={`/backlog/${encodeURIComponent(conflict.item_id)}`}
                      className="font-mono text-text-primary underline underline-offset-2 transition-colors duration-150 ease-kb hover:text-text-secondary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-primary"
                    >
                      {conflict.source_key}
                    </Link>
                    {" · "}
                    <span className="break-words">{conflict.title}</span>
                    {" · "}
                    <span className="font-mono text-text-muted">
                      {conflict.fields.join(", ")}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {importError && (
            <p role="alert" className="text-signal-fail">
              {importError}
            </p>
          )}
        </div>
      )}

      <div className={cn(itemId && "hidden lg:block")}>
        <BotProposals repo={repoFilter || undefined} />
      </div>

      <div className="min-w-0 lg:grid lg:min-h-[calc(100dvh-3.5rem)] lg:grid-cols-[18rem_minmax(0,1fr)]">
        <div
          className={cn(
            "min-w-0 lg:border-r lg:border-border-subtle",
            itemId ? "hidden lg:block" : "block",
          )}
        >
          <QueryState
            query={backlogQuery}
            isEmpty={(items) => items.length === 0}
            loading={<SkeletonRows count={4} label="Cargando backlog" />}
            empty={
              <EmptyState
                title="Sin ítems en el backlog"
                description="Anota una idea o importa docs/brain/backlog.md tras seleccionar un repositorio."
                action={
                  <Button variant="primary" size="sm" onClick={() => setNewOpen(true)}>
                    Nueva idea
                  </Button>
                }
              />
            }
            errorTitle="No se pudo cargar el backlog"
          >
            {(items) => {
              const hasMatches =
                statusFilter === "all"
                  ? items.some((i) => i.status !== "ARCHIVED")
                  : items.some((i) => matchesStatusFilter(i, statusFilter));
              if (!hasMatches) {
                return (
                  <EmptyState
                    compact
                    title="Sin resultados para este filtro"
                    description="Prueba otro estado o crea una nueva idea."
                    action={
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => setStatusFilter("all")}
                      >
                        Ver todas
                      </Button>
                    }
                  />
                );
              }
              return (
                <BacklogList
                  items={items}
                  allItems={items}
                  activeItemId={itemId}
                  statusFilter={statusFilter}
                />
              );
            }}
          </QueryState>
        </div>

        <div className={cn("min-w-0", itemId ? "block" : "hidden lg:block")}>
          {itemId ? (
            <BacklogDetail key={itemId} itemId={itemId} allItems={allItems} meta={meta} />
          ) : (
            <EmptyState
              title="Selecciona un ítem o crea una nueva idea"
              description="Organiza fases y specs antes de llevarlas a Discovery o lanzarlas a la fábrica."
              action={
                <Button variant="primary" size="sm" onClick={() => setNewOpen(true)}>
                  Nueva idea
                </Button>
              }
            />
          )}
        </div>
      </div>

      <BacklogItemSheet
        open={newOpen}
        onClose={() => setNewOpen(false)}
        meta={meta}
        phases={phases}
        defaultRepoAlias={repoFilter || undefined}
        onSaved={(saved) => navigate(`/backlog/${encodeURIComponent(saved.item_id)}`)}
      />
    </>
  );
}
