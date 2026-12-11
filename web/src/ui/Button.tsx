import { forwardRef, type ComponentPropsWithoutRef } from "react";
import { Link, type LinkProps } from "react-router";
import { cn } from "./cn";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
export type ButtonSize = "md" | "sm";

const VARIANT: Record<ButtonVariant, string> = {
  primary:
    "bg-accent-primary text-accent-contrast border border-accent-primary hover:opacity-90",
  secondary:
    "bg-surface text-text-primary border border-border-strong hover:bg-surface-subtle",
  ghost: "bg-transparent text-text-secondary border border-transparent hover:bg-surface-subtle hover:text-text-primary",
  danger: "bg-transparent text-signal-fail border border-transparent hover:bg-surface-subtle",
};

const SIZE: Record<ButtonSize, string> = {
  // Touch target >= 44px on mobile; denser on desktop.
  md: "min-h-touch px-4 text-body lg:min-h-9 lg:text-dense",
  sm: "min-h-touch px-3 text-dense lg:min-h-8 lg:text-meta",
};

export function buttonClass(variant: ButtonVariant = "secondary", size: ButtonSize = "md", className?: string) {
  return cn(
    "inline-flex shrink-0 items-center justify-center gap-2 rounded-control font-medium whitespace-nowrap select-none",
    "transition-[background-color,opacity,color] duration-150 ease-kb active:opacity-70",
    "disabled:pointer-events-none disabled:opacity-40",
    VARIANT[variant],
    SIZE[size],
    className,
  );
}

type ButtonProps = ComponentPropsWithoutRef<"button"> & {
  variant?: ButtonVariant;
  size?: ButtonSize;
  busy?: boolean;
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "md", busy = false, className, type = "button", disabled, children, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      className={buttonClass(variant, size, className)}
      {...rest}
    >
      {children}
    </button>
  );
});

export function ButtonLink({
  variant = "secondary",
  size = "md",
  className,
  ...rest
}: LinkProps & { variant?: ButtonVariant; size?: ButtonSize }) {
  return <Link className={buttonClass(variant, size, className)} {...rest} />;
}

/** Square icon-only button with mandatory accessible label. */
export const IconButton = forwardRef<
  HTMLButtonElement,
  ComponentPropsWithoutRef<"button"> & { label: string }
>(function IconButton({ label, className, type = "button", children, ...rest }, ref) {
  return (
    <button
      ref={ref}
      type={type}
      aria-label={label}
      title={label}
      className={cn(
        "inline-flex size-touch shrink-0 items-center justify-center rounded-control text-text-secondary",
        "transition-colors duration-150 ease-kb hover:bg-surface-subtle hover:text-text-primary active:opacity-70 lg:size-8",
        className,
      )}
      {...rest}
    >
      {children}
    </button>
  );
});
