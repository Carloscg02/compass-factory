import type { ComponentPropsWithoutRef, ReactNode } from "react";
import { Link, type LinkProps } from "react-router";
import type { SignalTone } from "@/domain/status";
import { cn } from "./cn";
import { toneTextClass } from "./Status";

/* -------------------------------------------------------------------------- */
/* Section: uppercase mono heading + 1px divider. Lives on the canvas.         */
/* -------------------------------------------------------------------------- */

type SectionProps = {
  title: string;
  /** Optional numeric counter rendered tabular next to the heading. */
  count?: number;
  /** Optional semantic tone coloring the `//` index prefix and active count. */
  tone?: SignalTone;
  /** Optional leading element before the heading. */
  leading?: ReactNode;
  /** Right-aligned action (filters, "+ Nueva"...). */
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  id?: string;
};

export function Section({ title, count, tone, leading, action, children, className, id }: SectionProps) {
  const headingId = id ? `${id}-heading` : undefined;
  const activeTone = tone && (count === undefined || count > 0) ? tone : undefined;
  return (
    <section aria-labelledby={headingId} className={cn("min-w-0", className)}>
      <header className="flex min-h-10 flex-wrap items-center gap-x-2 gap-y-2 border-b border-border-subtle px-4 py-1.5 lg:px-6">
        {leading}
        {activeTone && (
          <span aria-hidden="true" className={cn("font-mono text-meta font-semibold", toneTextClass(activeTone))}>
            //
          </span>
        )}
        <h2
          id={headingId}
          className="font-mono text-meta font-medium uppercase tracking-wide text-text-muted"
        >
          {title}
        </h2>
        {typeof count === "number" && (
          <span
            className={cn(
              "num font-mono text-meta",
              activeTone ? cn(toneTextClass(activeTone), "font-semibold") : "text-text-muted",
            )}
          >
            {count}
          </span>
        )}
        {action && <div className="ml-auto flex items-center gap-2">{action}</div>}
      </header>
      {children}
    </section>
  );
}

/* -------------------------------------------------------------------------- */
/* Row anatomy: [leading] title / meta ........ [trailing]                     */
/* Full-bleed, square, separated by a 1px divider. Never a card.               */
/* -------------------------------------------------------------------------- */

type RowContentProps = {
  leading?: ReactNode;
  title: ReactNode;
  meta?: ReactNode;
  trailing?: ReactNode;
};

const ROW_BASE =
  "group relative flex w-full min-w-0 items-center gap-3 border-b border-border-subtle px-4 py-3 text-left min-h-14 lg:min-h-12 lg:px-6";
const ROW_INTERACTIVE =
  "cursor-pointer transition-colors duration-150 ease-kb hover:bg-surface-subtle active:opacity-70 focus-visible:-outline-offset-2";

function RowContent({ leading, title, meta, trailing }: RowContentProps) {
  return (
    <>
      {leading && <span className="flex shrink-0 items-center self-start pt-1">{leading}</span>}
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="truncate text-body font-medium text-text-primary lg:text-dense">
          {title}
        </span>
        {meta && (
          <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-text-secondary">
            {meta}
          </span>
        )}
      </span>
      {trailing && (
        <span className="flex shrink-0 items-center gap-2 text-meta text-text-muted">
          {trailing}
        </span>
      )}
    </>
  );
}

export function Row({
  className,
  leading,
  title,
  meta,
  trailing,
  ...rest
}: RowContentProps & Omit<ComponentPropsWithoutRef<"div">, "title">) {
  return (
    <div className={cn(ROW_BASE, className)} {...rest}>
      <RowContent leading={leading} title={title} meta={meta} trailing={trailing} />
    </div>
  );
}

export function RowLink({
  className,
  leading,
  title,
  meta,
  trailing,
  ...rest
}: RowContentProps & Omit<LinkProps, "title">) {
  return (
    <Link className={cn(ROW_BASE, ROW_INTERACTIVE, className)} {...rest}>
      <RowContent leading={leading} title={title} meta={meta} trailing={trailing} />
    </Link>
  );
}

export function RowButton({
  className,
  leading,
  title,
  meta,
  trailing,
  type = "button",
  ...rest
}: RowContentProps & Omit<ComponentPropsWithoutRef<"button">, "title">) {
  return (
    <button type={type} className={cn(ROW_BASE, ROW_INTERACTIVE, className)} {...rest}>
      <RowContent leading={leading} title={title} meta={meta} trailing={trailing} />
    </button>
  );
}

/** Inline separator for row meta: "repo · sdd · 3m". */
export function MetaSep() {
  return (
    <span aria-hidden="true" className="text-text-muted">
      ·
    </span>
  );
}

/** Semantic list wrapper so screen readers announce item counts. */
export function RowList({ children, label }: { children: ReactNode; label?: string }) {
  return (
    <ul aria-label={label} className="min-w-0">
      {children}
    </ul>
  );
}
