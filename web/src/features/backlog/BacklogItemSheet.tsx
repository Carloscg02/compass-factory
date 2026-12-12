import { useId, useState, type FormEvent } from "react";
import type {
  BacklogItem,
  BacklogItemKind,
  BacklogPriority,
  MetaResponse,
} from "@/api/types";
import { useCreateBacklogItem, useUpdateBacklogItem } from "@/hooks/useBacklog";
import { Button } from "@/ui/Button";
import { SelectField, TextArea, TextField } from "@/ui/Field";
import { Sheet } from "@/ui/Sheet";
import { errorMessage } from "@/ui/States";

const PRIORITY_OPTIONS: { value: BacklogPriority; label: string }[] = [
  { value: "P0", label: "P0 — Crítica" },
  { value: "P1", label: "P1 — Alta" },
  { value: "P2", label: "P2 — Media" },
  { value: "P3", label: "P3 — Baja" },
];

const KIND_OPTIONS: { value: BacklogItemKind; label: string }[] = [
  { value: "feature", label: "Feature / Spec" },
  { value: "phase", label: "Fase (agrupador)" },
];

function BacklogItemForm({
  meta,
  item,
  phases,
  defaultRepoAlias,
  defaultParentId,
  onClose,
  onSaved,
}: {
  meta?: MetaResponse;
  item?: BacklogItem;
  phases: BacklogItem[];
  defaultRepoAlias?: string;
  defaultParentId?: string | null;
  onClose: () => void;
  onSaved?: (saved: BacklogItem) => void;
}) {
  const formId = useId();
  const isEdit = Boolean(item);
  const createMutation = useCreateBacklogItem();
  const updateMutation = useUpdateBacklogItem();
  const isPending = createMutation.isPending || updateMutation.isPending;

  const repos = meta?.repos ?? [];
  const initialRepo =
    item?.repo_alias || defaultRepoAlias || repos[0]?.alias || "";

  const [repoAlias, setRepoAlias] = useState(initialRepo);
  const [kind, setKind] = useState<BacklogItemKind>(item?.kind ?? "feature");
  const [parentId, setParentId] = useState<string>(item?.parent_id ?? defaultParentId ?? "");
  const [priority, setPriority] = useState<BacklogPriority>(item?.priority ?? "P2");
  const [title, setTitle] = useState(item?.title ?? "");
  const [summary, setSummary] = useState(item?.summary ?? "");
  const [detailsMd, setDetailsMd] = useState(item?.details_md ?? "");
  const [formError, setFormError] = useState<string | null>(null);

  const selectedRepo = repoAlias || repos[0]?.alias || "";
  const repoPhases = phases.filter(
    (p) => p.kind === "phase" && p.repo_alias === selectedRepo && p.item_id !== item?.item_id,
  );

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const cleanedTitle = title.trim();
    if (!selectedRepo) {
      setFormError("Selecciona un repositorio.");
      return;
    }
    if (!cleanedTitle) {
      setFormError("El título es obligatorio.");
      return;
    }
    setFormError(null);

    try {
      if (isEdit && item) {
        const res = await updateMutation.mutateAsync({
          itemId: item.item_id,
          body: {
            title: cleanedTitle,
            summary: summary.trim(),
            details_md: detailsMd,
            priority,
            kind,
            parent_id: kind === "feature" ? parentId || null : null,
          },
        });
        onClose();
        onSaved?.(res.item);
      } else {
        const res = await createMutation.mutateAsync({
          repo_alias: selectedRepo,
          title: cleanedTitle,
          kind,
          parent_id: kind === "feature" ? parentId || null : null,
          summary: summary.trim(),
          details_md: detailsMd,
          priority,
        });
        onClose();
        onSaved?.(res.item);
      }
    } catch (err) {
      setFormError(errorMessage(err));
    }
  }

  return (
    <>
      <form id={formId} onSubmit={handleSubmit} className="flex flex-col gap-4 px-4 py-4 lg:px-6">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <SelectField
            label="Repositorio"
            value={selectedRepo}
            onChange={(event) => {
              setRepoAlias(event.target.value);
              setParentId("");
            }}
            options={repos.map((repo) => ({ value: repo.alias, label: repo.alias }))}
            disabled={isEdit || Boolean(defaultParentId) || repos.length === 0 || isPending}
          />

          <SelectField
            label="Tipo"
            value={kind}
            onChange={(event) => {
              const nextKind = event.target.value as BacklogItemKind;
              setKind(nextKind);
              if (nextKind === "phase") setParentId("");
            }}
            options={KIND_OPTIONS}
            disabled={Boolean(defaultParentId) || isPending}
          />
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <SelectField
            label="Prioridad"
            value={priority}
            onChange={(event) => setPriority(event.target.value as BacklogPriority)}
            options={PRIORITY_OPTIONS}
            disabled={isPending}
          />

          {kind === "feature" && (
            <SelectField
              label="Fase padre (opcional)"
              value={parentId}
              onChange={(event) => setParentId(event.target.value)}
              placeholder="Ninguna (standalone)"
              options={repoPhases.map((p) => ({ value: p.item_id, label: p.title }))}
              disabled={isPending}
            />
          )}
        </div>

        <TextField
          label="Título"
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          placeholder={kind === "phase" ? "Ej: Fase 5 — Integraciones" : "Ej: Exportar métricas CSV"}
          disabled={isPending}
        />

        <TextField
          label="Resumen"
          value={summary}
          onChange={(event) => setSummary(event.target.value)}
          placeholder="Resumen breve de una línea…"
          disabled={isPending}
        />

        <TextArea
          label="Detalles (Markdown)"
          value={detailsMd}
          onChange={(event) => setDetailsMd(event.target.value)}
          placeholder="Requisitos, criterios de aceptación y notas técnicas en Markdown…"
          rows={6}
          disabled={isPending}
        />

        {formError && (
          <p role="alert" className="text-meta text-signal-fail">
            {formError}
          </p>
        )}
      </form>
      <div className="flex items-center justify-end gap-2 border-t border-border-subtle px-4 py-3 lg:px-6">
        <Button variant="ghost" onClick={onClose} disabled={isPending}>
          Cancelar
        </Button>
        <Button
          type="submit"
          form={formId}
          variant="primary"
          busy={isPending}
          disabled={repos.length === 0}
        >
          {isEdit ? "Guardar cambios" : "Crear ítem"}
        </Button>
      </div>
    </>
  );
}

export function BacklogItemSheet({
  open,
  onClose,
  meta,
  item,
  phases,
  defaultRepoAlias,
  defaultParentId,
  onSaved,
}: {
  open: boolean;
  onClose: () => void;
  meta?: MetaResponse;
  item?: BacklogItem;
  phases: BacklogItem[];
  defaultRepoAlias?: string;
  defaultParentId?: string | null;
  onSaved?: (saved: BacklogItem) => void;
}) {
  const isEdit = Boolean(item);

  return (
    <Sheet
      open={open}
      onClose={onClose}
      title={isEdit ? "Editar ítem de backlog" : "Nueva idea en backlog"}
      description={
        isEdit
          ? "Actualiza título, prioridad o especificación en Markdown."
          : "Registra una feature o fase para refinar en Discovery o lanzar después."
      }
    >
      {open && (
        <BacklogItemForm
          key={`${item?.item_id ?? "new"}-${defaultParentId ?? ""}-${defaultRepoAlias ?? ""}`}
          meta={meta}
          item={item}
          phases={phases}
          defaultRepoAlias={defaultRepoAlias}
          defaultParentId={defaultParentId}
          onClose={onClose}
          onSaved={onSaved}
        />
      )}
    </Sheet>
  );
}
