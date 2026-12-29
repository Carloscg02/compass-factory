import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "@/api/client";
import { previewContract } from "@/api/endpoints";
import type {
  ContractPreview,
  ContractSource,
  ContractSubmission,
  ContractTerms,
} from "@/api/types";

const CHANGED = "El encargo ha cambiado desde que lo abriste. Revísalo de nuevo antes de lanzar.";

/** Contract that launching would freeze, plus the edits that the server has not checked yet. */
export function useOrderContract(source: ContractSource) {
  const queryClient = useQueryClient();
  const queryKey = ["contract", source];
  const query = useQuery({
    queryKey,
    queryFn: () => previewContract(source),
    // Never replace what the person is reading. The server rejects anything out of date.
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    gcTime: 0,
  });
  const [edited, setEdited] = useState<ContractTerms | null>(null);
  const shown = query.data;
  const explicitAssistance = "session_id" in source;

  /** Check edits before assembling the agreement and reporting any remaining gaps. */
  async function prepare(mayConfirm: boolean) {
    if (!shown) throw new Error("El contrato todavía no está listo.");
    let current: ContractPreview = shown;
    if (edited) {
      current = await previewContract({ ...source, terms: edited });
      if (
        current.source_rev !== shown.source_rev ||
        current.title !== shown.title ||
        current.max_calls !== shown.max_calls ||
        current.delivery !== shown.delivery ||
        current.automatic_merge !== shown.automatic_merge
      ) {
        throw new ApiError(409, CHANGED);
      }
      queryClient.setQueryData(queryKey, current);
      setEdited(null);
    }
    if (current.errors.length > 0) throw new Error(current.errors.join(" "));
    const { terms, digest, source_rev, gaps } = current;
    const submission: ContractSubmission = {
      terms, digest, source_rev, confirm: mayConfirm && gaps.length === 0,
    };
    return { submission, gaps };
  }

  function reload() {
    setEdited(null);
    void query.refetch();
  }

  return {
    query,
    shown,
    terms: edited ?? shown?.terms,
    edit: setEdited,
    prepare,
    reload,
    /** Edits not checked yet. Until then nobody knows if the order is complete. */
    unchecked: edited !== null,
    explicitAssistance,
    needsAssistance: explicitAssistance && edited === null && Boolean(shown?.gaps.length),
    canLaunch: Boolean(shown) && (edited !== null || shown?.errors.length === 0),
  };
}

export type OrderContractState = ReturnType<typeof useOrderContract>;
