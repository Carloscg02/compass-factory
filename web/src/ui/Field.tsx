import {
  forwardRef,
  useId,
  useRef,
  type ComponentPropsWithoutRef,
  type ReactNode,
} from "react";
import { ChevronDown, Search, X } from "lucide-react";
import { IconButton } from "./Button";
import { cn } from "./cn";

const CONTROL =
  "w-full min-w-0 rounded-control border border-border-strong bg-surface-subtle px-3 text-body text-text-primary " +
  "placeholder:text-text-muted transition-colors duration-150 ease-kb " +
  "hover:border-text-muted focus:border-accent-primary focus:outline-none " +
  "aria-[invalid=true]:border-signal-fail disabled:opacity-50 lg:text-dense";

type FieldShellProps = {
  label: string;
  hint?: ReactNode;
  error?: string | null;
  children: (ids: { id: string; describedBy?: string; invalid: boolean }) => ReactNode;
  className?: string;
};

/** Label + control + hint/error, wired with ids for accessibility. */
export function FieldShell({ label, hint, error, children, className }: FieldShellProps) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(" ") || undefined;
  return (
    <div className={cn("flex min-w-0 flex-col gap-1.5", className)}>
      <label htmlFor={id} className="text-dense font-medium text-text-primary lg:text-meta">
        {label}
      </label>
      {children({ id, describedBy, invalid: Boolean(error) })}
      {hint && !error && (
        <p id={hintId} className="text-meta text-text-muted">
          {hint}
        </p>
      )}
      {error && (
        <p id={errorId} role="alert" className="text-meta text-signal-fail">
          {error}
        </p>
      )}
    </div>
  );
}

type CommonFieldProps = { label: string; hint?: ReactNode; error?: string | null; className?: string };

export const TextField = forwardRef<
  HTMLInputElement,
  CommonFieldProps & Omit<ComponentPropsWithoutRef<"input">, "className">
>(function TextField({ label, hint, error, className, ...rest }, ref) {
  return (
    <FieldShell label={label} hint={hint} error={error} className={className}>
      {({ id, describedBy, invalid }) => (
        <input
          ref={ref}
          id={id}
          aria-describedby={describedBy}
          aria-invalid={invalid || undefined}
          className={cn(CONTROL, "min-h-touch lg:min-h-9")}
          {...rest}
        />
      )}
    </FieldShell>
  );
});

export const TextArea = forwardRef<
  HTMLTextAreaElement,
  CommonFieldProps & Omit<ComponentPropsWithoutRef<"textarea">, "className">
>(function TextArea({ label, hint, error, className, rows = 4, ...rest }, ref) {
  return (
    <FieldShell label={label} hint={hint} error={error} className={className}>
      {({ id, describedBy, invalid }) => (
        <textarea
          ref={ref}
          id={id}
          rows={rows}
          aria-describedby={describedBy}
          aria-invalid={invalid || undefined}
          className={cn(CONTROL, "resize-y py-2.5")}
          {...rest}
        />
      )}
    </FieldShell>
  );
});

/** Alone at the top of a list: its label is only read aloud. */
export function SearchField({
  label,
  value,
  onValue,
  className,
  ...rest
}: { label: string; value: string; onValue: (value: string) => void } & Omit<
  ComponentPropsWithoutRef<"input">,
  "type" | "value" | "onChange"
>) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <div className={cn("relative min-w-0", className)}>
      <Search
        aria-hidden="true"
        strokeWidth={1.5}
        className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-text-muted"
      />
      <input
        type="search"
        aria-label={label}
        enterKeyHint="search"
        autoComplete="off"
        className={cn(CONTROL, "min-h-touch pr-11 pl-9 lg:min-h-9 [&::-webkit-search-cancel-button]:hidden")}
        {...rest}
        ref={input}
        value={value}
        onChange={(event) => onValue(event.target.value)}
      />
      {value && (
        <IconButton
          label="Borrar la búsqueda"
          className="absolute top-1/2 right-0 -translate-y-1/2"
          onClick={() => {
            onValue("");
            input.current?.focus();
          }}
        >
          <X aria-hidden="true" className="size-4" strokeWidth={1.5} />
        </IconButton>
      )}
    </div>
  );
}

export type SelectOption = { value: string; label: string };

export const SelectField = forwardRef<
  HTMLSelectElement,
  CommonFieldProps & { options: readonly SelectOption[]; placeholder?: string } & Omit<
      ComponentPropsWithoutRef<"select">,
      "className"
    >
>(function SelectField({ label, hint, error, className, options, placeholder, ...rest }, ref) {
  return (
    <FieldShell label={label} hint={hint} error={error} className={className}>
      {({ id, describedBy, invalid }) => (
        <div className="relative min-w-0">
          <select
            ref={ref}
            id={id}
            aria-describedby={describedBy}
            aria-invalid={invalid || undefined}
            className={cn(CONTROL, "min-h-touch appearance-none pr-9 lg:min-h-9")}
            {...rest}
          >
            {placeholder !== undefined && <option value="">{placeholder}</option>}
            {options.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <ChevronDown
            aria-hidden="true"
            strokeWidth={1.5}
            className="pointer-events-none absolute top-1/2 right-3 size-4 -translate-y-1/2 text-text-muted"
          />
        </div>
      )}
    </FieldShell>
  );
});

/** Native checkbox styled as a sober switch (role="switch"). */
export function Toggle({
  label,
  description,
  checked,
  onChange,
  disabled,
}: {
  label: string;
  description?: ReactNode;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
}) {
  const id = useId();
  return (
    <label
      htmlFor={id}
      className="relative flex min-h-touch cursor-pointer items-center gap-3 lg:min-h-9"
    >
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="text-dense font-medium text-text-primary lg:text-meta">{label}</span>
        {description && <span className="text-meta text-text-muted">{description}</span>}
      </span>
      <input
        id={id}
        type="checkbox"
        role="switch"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
        className="peer absolute inset-0 z-10 size-full cursor-pointer opacity-0 disabled:cursor-not-allowed"
      />
      <span
        aria-hidden="true"
        className={cn(
          "relative h-6 w-10 shrink-0 rounded-full border transition-colors duration-150 ease-kb",
          "peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-accent-primary",
          checked ? "border-accent-primary bg-accent-primary" : "border-border-strong bg-surface-subtle",
        )}
      >
        <span
          className={cn(
            "absolute top-0.5 left-0.5 size-4.5 rounded-full transition-transform duration-150 ease-kb",
            checked ? "translate-x-4 bg-accent-contrast" : "translate-x-0 bg-text-muted",
          )}
        />
      </span>
    </label>
  );
}
