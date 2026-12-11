import type { ReactNode } from "react";
import { Button } from "./Button";
import { cn } from "./cn";
import { SignalGlyph } from "./Status";

const EMPTY_STANDBY_DOTS: readonly (readonly [number, number])[] = [
  [0, 0],
  [2, 0],
  [4, 0],
  [6, 0],
  [1, 1],
  [3, 1],
  [5, 1],
];

/* ------------------------------------------------------------------ */
/* Loading — skeletons share the exact geometry of populated rows.     */
/* ------------------------------------------------------------------ */

export function SkeletonBar({ className }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cn("block h-3 rounded-control bg-surface-subtle motion-safe:animate-skeleton", className)}
    />
  );
}

export function SkeletonRows({ count = 3, label = "Cargando" }: { count?: number; label?: string }) {
  return (
    <div role="status" aria-label={label} aria-busy="true" className="min-w-0">
      {Array.from({ length: count }, (_, index) => (
        <div
          key={index}
          className="flex min-h-14 items-center gap-3 border-b border-border-subtle px-4 py-3 lg:min-h-12 lg:px-6"
        >
          <SignalGlyph tone="idle" className="mt-1 self-start opacity-35" />
          <span className="flex min-w-0 flex-1 flex-col gap-2">
            <SkeletonBar className={index % 2 === 0 ? "w-3/5" : "w-2/5"} />
            <SkeletonBar className="h-2.5 w-1/3" />
          </span>
          <SkeletonBar className="w-10" />
        </div>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Empty — useful sentence + optional action, aligned to the canvas.   */
/* ------------------------------------------------------------------ */

export function EmptyState({
  title,
  description,
  action,
  compact = false,
}: {
  title: string;
  description?: ReactNode;
  action?: ReactNode;
  compact?: boolean;
}) {
  return (
    <div
      data-state="empty"
      className={cn(
        "flex min-w-0 flex-col items-start gap-1 border-b border-border-subtle px-4 lg:px-6",
        compact ? "py-4" : "py-8",
      )}
    >
      {!compact && (
        <svg
          viewBox="0 0 36 10"
          fill="currentColor"
          aria-hidden="true"
          focusable="false"
          className="mb-2 h-2.5 w-auto text-border-strong"
        >
          {EMPTY_STANDBY_DOTS.map(([col, row]) => (
            <circle key={`${col}-${row}`} cx={2.5 + col * 5} cy={2.5 + row * 5} r={1.2} />
          ))}
        </svg>
      )}
      <p className="text-body font-medium text-text-primary lg:text-dense">{title}</p>
      {description && <p className="max-w-reading text-dense text-text-secondary lg:text-meta">{description}</p>}
      {action && <div className="mt-3">{action}</div>}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Error — clear message + recovery action.                            */
/* ------------------------------------------------------------------ */

export function errorMessage(error: unknown): string {
  if (error && typeof error === "object" && "detail" in error) {
    const detail = (error as { detail: unknown }).detail;
    if (typeof detail === "string" && detail) return detail;
  }
  if (error instanceof Error && error.message) return error.message;
  return "Error inesperado.";
}

export function ErrorState({
  title = "No se pudo cargar",
  error,
  onRetry,
}: {
  title?: string;
  error?: unknown;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      data-state="error"
      className="flex min-w-0 flex-col items-start gap-1 border-b border-border-subtle px-4 py-6 lg:px-6"
    >
      <p className="inline-flex items-center gap-2 text-body font-medium text-text-primary lg:text-dense">
        <SignalGlyph tone="fail" />
        {title}
      </p>
      {error !== undefined && (
        <p className="max-w-reading break-words text-dense text-text-secondary lg:text-meta">{errorMessage(error)}</p>
      )}
      {onRetry && (
        <Button size="sm" className="mt-3" onClick={onRetry}>
          Reintentar
        </Button>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* QueryState — enforces the 4 mandatory states (Ley 3) for any async. */
/* ------------------------------------------------------------------ */

type QueryLike<T> = {
  data: T | undefined;
  isPending: boolean;
  isError: boolean;
  error: unknown;
  refetch: () => unknown;
};

export function QueryState<T>({
  query,
  isEmpty,
  loading,
  empty,
  errorTitle,
  onRetry,
  children,
}: {
  query: QueryLike<T>;
  isEmpty: (data: T) => boolean;
  loading?: ReactNode;
  empty: ReactNode;
  errorTitle?: string;
  onRetry?: () => void;
  children: (data: T) => ReactNode;
}) {
  if (query.isPending) return <>{loading ?? <SkeletonRows />}</>;
  if (query.isError || query.data === undefined) {
    return (
      <ErrorState
        title={errorTitle}
        error={query.error}
        onRetry={onRetry ?? (() => void query.refetch())}
      />
    );
  }
  if (isEmpty(query.data)) return <>{empty}</>;
  return <>{children(query.data)}</>;
}
