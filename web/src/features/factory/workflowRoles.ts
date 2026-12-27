import type { MetaResponse, RoleRouting } from "@/api/types";

export interface WorkflowRoleSpec {
  role: string;
  stages: string[];
  optional?: boolean;
}

export function withRepoWorkflows(
  meta: MetaResponse | undefined,
  repoAlias: string,
): MetaResponse | undefined {
  const local = meta?.repo_workflows?.[repoAlias];
  if (!meta || !local) return meta;
  return { ...meta, ...local, legacy_workflows: local.legacy_workflows };
}

export function resolveWorkflow(
  name: string | null | undefined,
  meta?: MetaResponse,
) {
  const profile = meta?.workflows.find((item) => item.name === name);
  // A custom profile wins over the silent built-in aliases, just as on the server.
  if (profile || (name !== "compass-odd" && name !== "odd-no-rdd")) return profile;
  const legacy = meta?.legacy_workflows?.[name];
  if (legacy) return { ...legacy, name: "odd" };
  const odd = meta?.workflows.find((item) => item.name === "odd");
  if (!odd || name !== "odd-no-rdd") return odd;
  return { ...odd, stages: odd.stages?.filter((stage) => stage.id !== "review") };
}

export function getWorkflowRoleSpecs(
  workflowName: string | null | undefined,
  meta?: MetaResponse,
  opts?: { includeRefuter?: boolean },
): WorkflowRoleSpec[] {
  const wf = resolveWorkflow(workflowName, meta);
  const stages = wf?.stages;
  if (!stages || stages.length === 0) {
    return Object.keys(meta?.effective_settings.roles ?? {}).map((role) => ({
      role,
      stages: [],
    }));
  }

  const byRole = new Map<string, WorkflowRoleSpec>();
  const refuters: WorkflowRoleSpec[] = [];

  for (const stage of stages) {
    if (!stage.enabled) continue;
    if (stage.kind === "agent" && stage.role) {
      const existing = byRole.get(stage.role);
      if (existing) {
        if (!existing.stages.includes(stage.id)) {
          existing.stages.push(stage.id);
        }
      } else {
        byRole.set(stage.role, { role: stage.role, stages: [stage.id] });
      }
    }
    if (opts?.includeRefuter && stage.refuter_role) {
      const label = `${stage.id} · opcional`;
      const existingRef = refuters.find((item) => item.role === stage.refuter_role);
      if (existingRef) {
        if (!existingRef.stages.includes(label)) {
          existingRef.stages.push(label);
        }
      } else {
        refuters.push({
          role: stage.refuter_role,
          stages: [label],
          optional: true,
        });
      }
    }
  }

  const ordered = Array.from(byRole.values());
  for (const ref of refuters) {
    if (!byRole.has(ref.role)) {
      ordered.push(ref);
    }
  }
  return ordered;
}

export function workflowSupportsRefuter(
  workflowName: string | null | undefined,
  meta?: MetaResponse,
): boolean {
  const wf = resolveWorkflow(workflowName, meta);
  if (!wf?.stages) return false;
  return wf.stages.some((stage) => stage.enabled && Boolean(stage.refuter_role));
}

export function getDecisionGateStageId(
  workflowName: string | null | undefined,
  meta?: MetaResponse,
): string | null {
  const wf = resolveWorkflow(workflowName, meta);
  if (!wf?.stages) return null;
  const gate = wf.stages.find(
    (stage) => stage.enabled && (stage.decision_gate || (stage.id === "spec" && !stage.read_only)),
  );
  return gate?.id ?? null;
}

export function pruneRoleOverridesForWorkflow(
  overrides: Record<string, RoleRouting>,
  allowedRoles: readonly string[],
): Record<string, RoleRouting> {
  const allowed = new Set(allowedRoles);
  const next: Record<string, RoleRouting> = {};
  for (const [role, routing] of Object.entries(overrides)) {
    if (allowed.has(role)) {
      next[role] = routing;
    }
  }
  return next;
}

export function getOrphanEffectiveRoles(meta?: MetaResponse): string[] {
  if (!meta) return [];
  const used = new Set<string>();
  for (const wf of meta.workflows) {
    for (const stage of wf.stages ?? []) {
      if (!stage.enabled) continue;
      if (stage.kind === "agent" && stage.role) used.add(stage.role);
      if (stage.refuter_role) used.add(stage.refuter_role);
    }
  }
  return Object.keys(meta.effective_settings.roles).filter((role) => !used.has(role));
}
