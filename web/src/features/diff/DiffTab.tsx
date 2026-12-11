import { useMemo } from "react";
import { useTaskDetailContext } from "@/features/task/TaskDetailLayout";
import { useDiff } from "@/hooks/useTaskDetail";
import { MetaSep, Section } from "@/ui/Layout";
import { EmptyState, QueryState, SkeletonRows } from "@/ui/States";
import { SignalGlyph } from "@/ui/Status";
import { DiffFile } from "./DiffFile";
import { parseUnifiedDiff } from "./parseUnifiedDiff";

/**
 * Task detail `Diff` subtab: fetches unified diff (`GET /api/tasks/{id}/diff`),
 * parses into collapsible per-file blocks, and handles 404/empty gracefully.
 */
export function DiffTab() {
  const { detail } = useTaskDetailContext();
  const diffQuery = useDiff(detail.task.task_id);

  const parsed = useMemo(() => {
    if (!diffQuery.data) return { files: [], truncated: false };
    return parseUnifiedDiff(diffQuery.data.diff);
  }, [diffQuery.data]);

  return (
    <div className="min-w-0 flex-1">
      <QueryState
        query={diffQuery}
        isEmpty={(data) => data === null || parsed.files.length === 0}
        loading={<SkeletonRows count={4} label="Cargando diff" />}
        empty={
          <EmptyState
            title="Esta tarea aún no ha producido cambios"
            description="Cuando existan modificaciones en el repositorio aparecerán aquí."
          />
        }
        errorTitle="No se pudo cargar el diff"
      >
        {(data) => {
          const totalAdd = parsed.files.reduce((sum, f) => sum + f.additions, 0);
          const totalDel = parsed.files.reduce((sum, f) => sum + f.deletions, 0);
          const isTruncated =
            parsed.truncated || Boolean(data?.source.toLowerCase().includes("truncat"));

          return (
            <Section
              id="diff-files"
              title="Archivos modificados"
              count={parsed.files.length}
              action={
                <span className="flex items-center gap-2 font-mono text-meta">
                  <span className="num text-signal-pass">+{totalAdd}</span>
                  <MetaSep />
                  <span className="num text-signal-fail">−{totalDel}</span>
                </span>
              }
            >
              {isTruncated && (
                <div
                  role="status"
                  className="flex min-w-0 items-center gap-2 border-b border-border-subtle px-4 py-2.5 text-meta text-text-secondary lg:px-6"
                >
                  <SignalGlyph tone="attention" />
                  <span>
                    Diff truncado por el servidor; parte de los cambios no se muestra.
                  </span>
                </div>
              )}

              {parsed.files.map((file) => (
                <DiffFile key={file.id} file={file} />
              ))}
            </Section>
          );
        }}
      </QueryState>
    </div>
  );
}
