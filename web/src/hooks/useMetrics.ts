import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getMetrics, patchBudgetSettings, patchModelSettings } from "@/api/endpoints";
import { queryKeys } from "@/api/keys";
import type {
  BudgetSettings,
  EffectiveRoleSetting,
  MetaResponse,
  MetricsFilters,
  PatchBudgetSettingsBody,
  PatchModelSettingsBody,
} from "@/api/types";

export function useMetrics(filters?: MetricsFilters) {
  return useQuery({
    queryKey: queryKeys.metrics(filters),
    queryFn: () => getMetrics(filters),
    select: (data) => data.metrics,
  });
}

function applyOptimisticMeta(prev: MetaResponse, body: PatchModelSettingsBody): MetaResponse {
  const clearPreset = Boolean(
    body.clear_preset || ("active_preset" in body && body.active_preset === null),
  );
  const nextActivePreset = clearPreset
    ? null
    : body.active_preset !== undefined
      ? body.active_preset
      : prev.effective_settings.active_preset;

  const presetDef = nextActivePreset ? prev.presets[nextActivePreset] : undefined;
  const nextRoles: Record<string, EffectiveRoleSetting> = {};

  for (const [role, setting] of Object.entries(prev.effective_settings.roles)) {
    if (body.reset_role_overrides && setting.source === "override") {
      const presetRole = presetDef?.roles[role];
      nextRoles[role] = presetRole
        ? { runner: presetRole.runner, model: presetRole.model, source: "preset" }
        : { ...setting, source: "base" };
      continue;
    }

    if (setting.source !== "override" && (clearPreset || body.active_preset !== undefined)) {
      const presetRole = presetDef?.roles[role];
      nextRoles[role] = presetRole
        ? { runner: presetRole.runner, model: presetRole.model, source: "preset" }
        : { ...setting, source: "base" };
      continue;
    }

    nextRoles[role] = { ...setting };
  }

  if (body.role_overrides) {
    for (const [role, routing] of Object.entries(body.role_overrides)) {
      if (routing === null) {
        const presetRole = presetDef?.roles[role];
        if (presetRole) {
          nextRoles[role] = { runner: presetRole.runner, model: presetRole.model, source: "preset" };
        } else if (nextRoles[role]) {
          nextRoles[role] = { ...nextRoles[role], source: "base" };
        }
      } else {
        nextRoles[role] = {
          runner: routing.runner,
          model: routing.model,
          source: "override",
        };
      }
    }
  }

  return {
    ...prev,
    effective_settings: {
      active_preset: nextActivePreset,
      roles: nextRoles,
    },
  };
}

export function usePatchModelSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: PatchModelSettingsBody) => patchModelSettings(body),
    onMutate: async (body) => {
      await queryClient.cancelQueries({ queryKey: queryKeys.meta });
      const previousMeta = queryClient.getQueryData<MetaResponse>(queryKeys.meta);
      if (previousMeta) {
        queryClient.setQueryData<MetaResponse>(
          queryKeys.meta,
          applyOptimisticMeta(previousMeta, body),
        );
      }
      return { previousMeta };
    },
    onError: (_err, _body, context) => {
      if (context?.previousMeta !== undefined) {
        queryClient.setQueryData(queryKeys.meta, context.previousMeta);
      }
    },
    onSuccess: (effectiveSettings) => {
      queryClient.setQueryData<MetaResponse>(queryKeys.meta, (prev) =>
        prev ? { ...prev, effective_settings: effectiveSettings } : prev,
      );
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.meta });
    },
  });
}

export function usePatchBudgetSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: PatchBudgetSettingsBody) => patchBudgetSettings(body),
    onSuccess: (budget: BudgetSettings) => {
      queryClient.setQueryData<MetaResponse>(queryKeys.meta, (prev) =>
        prev ? { ...prev, budget } : prev,
      );
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.meta });
    },
  });
}
