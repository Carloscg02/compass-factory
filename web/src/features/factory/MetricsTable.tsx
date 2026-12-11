import { useState } from "react";
import { formatCostUsd, formatTokensCompact } from "@/features/attention/time";
import { useMeta } from "@/hooks/useMeta";
import { useMetrics } from "@/hooks/useMetrics";
import { SelectField } from "@/ui/Field";
import { EmptyState, QueryState, SkeletonBar } from "@/ui/States";

function formatDurationSec(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "0s";
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const mins = Math.floor(seconds / 60);
  const rem = Math.round(seconds % 60);
  return `${mins}m ${String(rem).padStart(2, "0")}s`;
}

function MetricsSkeleton() {
  return (
    <div role="status" aria-label="Cargando métricas" aria-busy="true" className="min-w-0">
      {Array.from({ length: 3 }, (_, idx) => (
        <div
          key={idx}
          className="flex min-h-12 items-center justify-between gap-4 border-b border-border-subtle px-4 py-3 lg:px-6"
        >
          <SkeletonBar className="w-24" />
          <SkeletonBar className="w-10" />
          <SkeletonBar className="w-12" />
          <SkeletonBar className="w-14" />
          <SkeletonBar className="w-14" />
          <SkeletonBar className="w-16" />
        </div>
      ))}
    </div>
  );
}

export function MetricsTable() {
  const [repoFilter, setRepoFilter] = useState("");
  const [workflowFilter, setWorkflowFilter] = useState("");

  const metaQuery = useMeta();
  const metricsQuery = useMetrics({
    repo: repoFilter || undefined,
    workflow: workflowFilter || undefined,
  });

  const repos = metaQuery.data?.repos ?? [];
  const workflows = metaQuery.data?.workflows ?? [];

  return (
    <div className="min-w-0">
      <div className="grid grid-cols-1 gap-3 border-b border-border-subtle px-4 py-3 sm:grid-cols-2 lg:px-6">
        <SelectField
          label="Repositorio"
          value={repoFilter}
          onChange={(event) => setRepoFilter(event.target.value)}
          placeholder="Todos"
          options={repos.map((repo) => ({ value: repo.alias, label: repo.alias }))}
        />
        <SelectField
          label="Workflow"
          value={workflowFilter}
          onChange={(event) => setWorkflowFilter(event.target.value)}
          placeholder="Todos"
          options={workflows.map((wf) => ({ value: wf.name, label: wf.name }))}
        />
      </div>

      <QueryState
        query={metricsQuery}
        isEmpty={(rows) => rows.length === 0}
        loading={<MetricsSkeleton />}
        empty={
          <EmptyState
            title="Sin métricas registradas"
            description="No hay datos para los filtros seleccionados."
          />
        }
        errorTitle="No se pudieron cargar las métricas"
      >
        {(rows) => (
          <div className="min-w-0 overflow-x-auto border-b border-border-subtle">
            <table className="w-full min-w-max border-collapse text-left">
              <thead>
                <tr className="border-b border-border-subtle font-mono text-meta uppercase tracking-wide text-text-muted">
                  <th scope="col" className="py-2.5 pr-4 pl-4 font-medium lg:pl-6">
                    Workflow
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-right font-medium">
                    Tareas
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-right font-medium">
                    Éxito
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-right font-medium">
                    Coste medio
                  </th>
                  <th scope="col" className="px-3 py-2.5 text-right font-medium">
                    Duración media
                  </th>
                  <th scope="col" className="py-2.5 pr-4 pl-3 text-right font-medium lg:pr-6">
                    Tokens
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-subtle">
                {rows.map((row) => {
                  const totalTokens = row.total_input_tokens + row.total_output_tokens;
                  return (
                    <tr
                      key={row.workflow_name}
                      className="text-body transition-colors duration-150 ease-kb hover:bg-surface-subtle lg:text-dense"
                    >
                      <td className="py-3 pr-4 pl-4 font-medium text-text-primary lg:pl-6">
                        {row.workflow_name}
                      </td>
                      <td className="num px-3 py-3 text-right font-mono text-text-secondary">
                        {row.total_tasks}
                      </td>
                      <td className="num px-3 py-3 text-right font-mono text-text-secondary">
                        {Math.round(row.success_rate * 100)}%
                      </td>
                      <td className="num px-3 py-3 text-right font-mono text-text-secondary">
                        {formatCostUsd(row.avg_cost_usd)}
                      </td>
                      <td className="num px-3 py-3 text-right font-mono text-text-secondary">
                        {formatDurationSec(row.avg_duration_sec)}
                      </td>
                      <td className="num py-3 pr-4 pl-3 text-right font-mono text-text-secondary lg:pr-6">
                        {formatTokensCompact(totalTokens)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </QueryState>
    </div>
  );
}
