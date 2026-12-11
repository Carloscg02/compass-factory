import { useRef, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "./cn";

export type SegmentedOption<T extends string> = {
  value: T;
  label: ReactNode;
  /** Accessible name when label is an icon. */
  ariaLabel?: string;
  count?: number;
};

type SegmentedProps<T extends string> = {
  label: string;
  options: readonly SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  size?: "md" | "sm";
  className?: string;
};

/**
 * Sober segmented control (ARIA radiogroup, roving tabindex, arrow keys).
 * One bordered track; the active segment is filled with accent-primary.
 */
export function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
  size = "md",
  className,
}: SegmentedProps<T>) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);

  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const delta =
      event.key === "ArrowRight" || event.key === "ArrowDown"
        ? 1
        : event.key === "ArrowLeft" || event.key === "ArrowUp"
          ? -1
          : 0;
    if (delta === 0) return;
    event.preventDefault();
    const next = (index + delta + options.length) % options.length;
    onChange(options[next].value);
    refs.current[next]?.focus();
  }

  return (
    <div
      role="radiogroup"
      aria-label={label}
      className={cn(
        "inline-flex max-w-full min-w-0 items-stretch overflow-x-auto rounded-control border border-border-strong p-0.5",
        className,
      )}
    >
      {options.map((option, index) => {
        const active = option.value === value;
        return (
          <button
            key={option.value}
            ref={(el) => {
              refs.current[index] = el;
            }}
            type="button"
            role="radio"
            aria-checked={active}
            aria-label={option.ariaLabel}
            tabIndex={active ? 0 : -1}
            onClick={() => onChange(option.value)}
            onKeyDown={(event) => onKeyDown(event, index)}
            className={cn(
              "inline-flex shrink-0 items-center justify-center gap-1.5 rounded-control px-3 font-medium whitespace-nowrap",
              "transition-colors duration-150 ease-kb",
              size === "md" ? "min-h-10 text-dense lg:min-h-8 lg:text-meta" : "min-h-9 text-meta lg:min-h-7",
              active
                ? "bg-accent-primary text-accent-contrast"
                : "text-text-secondary hover:text-text-primary",
            )}
          >
            {option.label}
            {typeof option.count === "number" && (
              <span className={cn("num", active ? "opacity-70" : "text-text-muted")}>
                {option.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
