import { useId, useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import type { MetaResponse } from "@/api/types";
import { useCreateDiscoverySession } from "@/hooks/useDiscovery";
import { Button } from "@/ui/Button";
import { SelectField, TextArea } from "@/ui/Field";
import { Sheet } from "@/ui/Sheet";
import { errorMessage } from "@/ui/States";

export function NewSessionSheet({
  open,
  onClose,
  meta,
}: {
  open: boolean;
  onClose: () => void;
  meta?: MetaResponse;
}) {
  const formId = useId();
  const navigate = useNavigate();
  const createMutation = useCreateDiscoverySession();

  const repos = meta?.repos ?? [];
  const [repoAlias, setRepoAlias] = useState("");
  const [initialIdea, setInitialIdea] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const selectedRepo = repoAlias || repos[0]?.alias || "";

  function handleClose() {
    setFormError(null);
    createMutation.reset();
    onClose();
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const cleanedIdea = initialIdea.trim();
    if (!selectedRepo) {
      setFormError("Selecciona un repositorio.");
      return;
    }
    if (!cleanedIdea) {
      setFormError("Describe la idea inicial para iniciar la sesión.");
      return;
    }

    setFormError(null);
    try {
      const res = await createMutation.mutateAsync({
        repo_alias: selectedRepo,
        initial_idea: cleanedIdea,
      });
      setInitialIdea("");
      setRepoAlias("");
      onClose();
      navigate(`/discovery/${encodeURIComponent(res.session.session_id)}`);
    } catch (err) {
      setFormError(errorMessage(err));
    }
  }

  return (
    <Sheet
      open={open}
      onClose={handleClose}
      title="Nueva sesión de Discovery"
      description="Explora y refina una idea antes de lanzarla a la fábrica."
      footer={
        <>
          <Button variant="ghost" onClick={handleClose} disabled={createMutation.isPending}>
            Cancelar
          </Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            busy={createMutation.isPending}
            disabled={repos.length === 0}
          >
            Iniciar sesión
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={handleSubmit} className="flex flex-col gap-4 px-4 py-4 lg:px-6">
        <SelectField
          label="Repositorio"
          value={selectedRepo}
          onChange={(event) => setRepoAlias(event.target.value)}
          options={repos.map((repo) => ({ value: repo.alias, label: repo.alias }))}
          disabled={repos.length === 0 || createMutation.isPending}
        />

        <TextArea
          label="Idea inicial"
          value={initialIdea}
          onChange={(event) => setInitialIdea(event.target.value)}
          placeholder="Describe qué problema quieres resolver o qué funcionalidad explorar…"
          rows={4}
          disabled={createMutation.isPending}
        />

        {formError && (
          <p role="alert" className="text-meta text-signal-fail">
            {formError}
          </p>
        )}
      </form>
    </Sheet>
  );
}
