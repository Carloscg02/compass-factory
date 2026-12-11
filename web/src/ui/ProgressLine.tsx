import { cn } from "./cn";

type ProgressLineProps = {
  /** 0..1 determinate progress. Omit for indeterminate. */
  value?: number;
  label: string;
  className?: string;
};

/**
 * 5px full-bleed LED dot-matrix progress strip in signal-running. Sits on the
 * bottom edge of a live row, replacing its divider. Indeterminate mode sweeps
 * a traveling LED packet (disabled by prefers-reduced-motion).
 */
export function ProgressLine({ value, label, className }: ProgressLineProps) {
  const determinate = typeof value === "number" && Number.isFinite(value);
  const pct = determinate ? Math.round(Math.min(1, Math.max(0, value)) * 100) : undefined;
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={determinate ? 0 : undefined}
      aria-valuemax={determinate ? 100 : undefined}
      aria-valuenow={pct}
      className={cn("relative h-progress w-full overflow-hidden bg-border-subtle kb-led-strip", className)}
    >
      {determinate ? (
        <div
          className="h-full origin-left bg-signal-running transition-transform duration-200 ease-kb"
          style={{ transform: `scaleX(${(pct ?? 0) / 100})` }}
        />
      ) : (
        <div className="h-full w-2/5 bg-signal-running motion-safe:animate-progress-sweep" />
      )}
    </div>
  );
}
