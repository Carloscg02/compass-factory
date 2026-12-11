import type { ReactNode } from "react";
import { cn } from "./cn";

export type OptionRow<T extends string | number> = {
  value: T;
  title: ReactNode;
  description?: ReactNode;
  /** Small right-aligned annotation (e.g. "recomendada"). */
  hint?: ReactNode;
};

type OptionRowsProps<T extends string | number> = {
  name: string;
  legend: string;
  /** Visually hide the legend when a Section heading already names it. */
  hideLegend?: boolean;
  options: readonly OptionRow<T>[];
  value: T | null;
  onChange: (value: T) => void;
  disabled?: boolean;
  /** Show 1..N ordinal in mono before each option (ADR style). */
  numbered?: boolean;
};

/**
 * Selectable clean rows backed by native radios (fully accessible).
 * Selected row = filled radio + ordinal; never a colored card or pill.
 */
export function OptionRows<T extends string | number>({
  name,
  legend,
  hideLegend = false,
  options,
  value,
  onChange,
  disabled = false,
  numbered = false,
}: OptionRowsProps<T>) {
  return (
    <fieldset disabled={disabled} className="min-w-0">
      <legend className={cn(hideLegend ? "sr-only" : "px-4 pt-3 pb-1 text-meta text-text-muted lg:px-6")}>
        {legend}
      </legend>
      {options.map((option, index) => {
        const checked = value === option.value;
        const id = `${name}-${String(option.value)}`;
        return (
          <label
            key={String(option.value)}
            htmlFor={id}
            className={cn(
              "flex min-h-14 w-full min-w-0 cursor-pointer items-start gap-3 border-b border-border-subtle px-4 py-3 lg:min-h-12 lg:px-6",
              "transition-colors duration-150 ease-kb hover:bg-surface-subtle",
              "has-[:focus-visible]:outline-2 has-[:focus-visible]:-outline-offset-2 has-[:focus-visible]:outline-accent-primary",
              disabled && "cursor-not-allowed opacity-50",
            )}
          >
            <input
              id={id}
              type="radio"
              name={name}
              value={String(option.value)}
              checked={checked}
              onChange={() => onChange(option.value)}
              className="peer sr-only"
            />
            <span
              aria-hidden="true"
              className={cn(
                "mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border transition-colors duration-150 ease-kb",
                checked ? "border-accent-primary" : "border-border-strong",
              )}
            >
              <span
                className={cn(
                  "size-2.5 rounded-full bg-accent-primary transition-transform duration-150 ease-kb",
                  checked ? "scale-100" : "scale-0",
                )}
              />
            </span>
            {numbered && (
              <span className="num mt-0.5 w-4 shrink-0 font-mono text-dense text-text-muted">
                {index + 1}
              </span>
            )}
            <span className="flex min-w-0 flex-1 flex-col gap-0.5">
              <span className="text-body font-medium text-text-primary lg:text-dense">{option.title}</span>
              {option.description && (
                <span className="text-dense text-text-secondary lg:text-meta">{option.description}</span>
              )}
            </span>
            {option.hint && <span className="mt-0.5 shrink-0 text-meta text-text-muted">{option.hint}</span>}
          </label>
        );
      })}
    </fieldset>
  );
}
