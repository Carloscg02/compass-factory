import { useQuery } from "@tanstack/react-query";
import { resolveWorkflow } from "@/features/factory/workflowRoles";
import { getMeta } from "@/api/endpoints";
import { queryKeys } from "@/api/keys";
import type { MetaResponse, RepoEntry, WorkflowStageConfig } from "@/api/types";

export function useMeta() {
  return useQuery({
    queryKey: queryKeys.meta,
    queryFn: getMeta,
    staleTime: 60_000,
  });
}

function basename(path: string): string {
  const parts = path.replace(/\/+$/, "").split("/");
  return parts[parts.length - 1] || path;
}

export function resolveRepoAlias(repoPath: string, repos?: readonly RepoEntry[]): string {
  if (!repoPath) return "—";
  if (repos) {
    const clean = repoPath.replace(/\/+$/, "");
    const exact = repos.find((r) => r.path.replace(/\/+$/, "") === clean);
    if (exact) return exact.alias;
  }
  return basename(repoPath);
}

export function getWorkflowStages(
  workflowName: string,
  meta?: MetaResponse,
): readonly WorkflowStageConfig[] {
  const wf = resolveWorkflow(workflowName, meta);
  if (!wf?.stages) return [];
  return wf.stages.filter((stage) => stage.enabled);
}
