import { useId, useState, type FormEvent } from "react";
import { useResolveTask } from "@/hooks/useTaskDetail";
import { Button } from "@/ui/Button";
import { TextArea, TextField } from "@/ui/Field";
import { Sheet } from "@/ui/Sheet";
import { errorMessage } from "@/ui/States";

function ResolveTaskForm({
  taskId,
  onClose,
}: {
  taskId: string;
  onClose: () => void;
}) {
  const formId = useId();
  const checkboxId = useId();
  const resolveMutation = useResolveTask(taskId);
  const [commitRef, setCommitRef] = useState("");
  const [note, setNote] = useState("");
  const [pruneWorktree, setPruneWorktree] = useState(true);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const trimmedCommit = commitRef.trim();

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!trimmedCommit) {
      setSubmitError("Indica el SHA o referencia de commit que resuelve la tarea.");
      return;
    }
    setSubmitError(null);
    try {
      await resolveMutation.mutateAsync({
        commit_ref: trimmedCommit,
        note: note.trim() ? note.trim() : null,
        prune_worktree: pruneWorktree,
        requested_by: "kband",
      });
      onClose();
    } catch (err) {
      setSubmitError(errorMessage(err));
    }
  }

  return (
    <>
      <form
        id={formId}
        onSubmit={(event) => void handleSubmit(event)}
        className="divide-y divide-border-subtle"
      >
        <div className="space-y-4 px-4 py-4 lg:px-6">
          <TextField
            label="Commit de resolución (SHA o ref)"
            value={commitRef}
            required
            disabled={resolveMutation.isPending}
            placeholder="Ej. 6da810d8 o HEAD"
            hint="Se verifica en el repositorio local antes de completar la tarea."
            onChange={(event) => setCommitRef(event.target.value)}
          />

          <TextArea
            label="Nota de resolución (opcional)"
            rows={3}
            value={note}
            disabled={resolveMutation.isPending}
            placeholder="Ej. Corregido en local e integrado en master."
            onChange={(event) => setNote(event.target.value)}
          />

          <label
            htmlFor={checkboxId}
            className="flex min-h-touch cursor-pointer items-center gap-2.5 text-dense text-text-primary lg:min-h-8 lg:text-meta"
          >
            <input
              id={checkboxId}
              type="checkbox"
              checked={pruneWorktree}
              disabled={resolveMutation.isPending}
              className="size-4 rounded-control border border-border-strong accent-accent-primary"
              onChange={(event) => setPruneWorktree(event.target.checked)}
            />
            <span>Limpiar worktree local y rama temporal</span>
          </label>

          {submitError && (
            <p role="alert" className="text-meta text-signal-fail">
              {submitError}
            </p>
          )}
        </div>
      </form>

      <div className="flex items-center justify-end gap-2 border-t border-border-subtle px-4 py-3 lg:px-6">
        <Button variant="ghost" onClick={onClose} disabled={resolveMutation.isPending}>
          Cancelar
        </Button>
        <Button
          type="submit"
          form={formId}
          variant="primary"
          disabled={!trimmedCommit}
          busy={resolveMutation.isPending}
        >
          Confirmar resolución
        </Button>
      </div>
    </>
  );
}

export function ResolveTaskSheet({
  open,
  onClose,
  taskId,
}: {
  open: boolean;
  onClose: () => void;
  taskId: string;
}) {
  return (
    <Sheet
      open={open}
      onClose={onClose}
      title="Marcar tarea como resuelta"
      description="Transiciona la tarea a COMPLETED tras validar un commit existente en el repositorio y sincroniza el backlog."
    >
      {open && <ResolveTaskForm key={taskId} taskId={taskId} onClose={onClose} />}
    </Sheet>
  );
}
