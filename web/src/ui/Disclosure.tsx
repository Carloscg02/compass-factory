import { useEffect, useId, useRef, type ReactNode } from "react";
import { ChevronRight } from "lucide-react";
import { cn } from "./cn";

type DisclosureProps = {
  summary: ReactNode;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  children: ReactNode;
  className?: string;
  /** Right-aligned hint in the trigger (e.g. line count). */
  hint?: ReactNode;
};

/**
 * Discreet controlled disclosure (button + region). Controlled so callers
 * can open side-effects (e.g. a log stream) only while expanded.
 */
export function Disclosure({ summary, open, onOpenChange, children, className, hint }: DisclosureProps) {
  const regionId = useId();
  return (
    <div className={cn("min-w-0", className)}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={regionId}
        onClick={() => onOpenChange(!open)}
        className="inline-flex min-h-touch items-center gap-1 rounded-control text-meta text-text-muted transition-colors duration-150 ease-kb hover:text-text-primary lg:min-h-8"
      >
        <ChevronRight
          aria-hidden="true"
          className={cn(
            "size-3.5 transition-transform duration-200 ease-kb",
            open && "rotate-90",
          )}
          strokeWidth={1.5}
        />
        <span>{summary}</span>
        {hint && <span className="num ml-1 text-text-muted">{hint}</span>}
      </button>
      <div id={regionId} role="region" hidden={!open} className="min-w-0">
        {open && children}
      </div>
    </div>
  );
}

/** Bordered mono block: a real content frontier (console, code). */
export function ConsoleBlock({
  lines,
  emptyText = "Sin salida todavía.",
  label,
  maxLines = 12,
}: {
  lines: readonly string[];
  emptyText?: string;
  label: string;
  maxLines?: number;
}) {
  const visible = lines.slice(-maxLines);
  const ref = useRef<HTMLPreElement>(null);
  const last = visible[visible.length - 1];
  useEffect(() => {
    const el = ref.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [last, visible.length]);
  return (
    <pre
      ref={ref}
      aria-label={label}
      aria-live="polite"
      tabIndex={0}
      className="num max-h-60 min-w-0 overflow-auto rounded-control border border-border-strong bg-surface-subtle px-3 py-2 font-mono text-mono text-text-secondary"
    >
      {visible.length === 0 ? (
        <span className="text-text-muted">{emptyText}</span>
      ) : (
        visible.join("\n")
      )}
    </pre>
  );
}
