import { useEffect, useId, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import { IconButton } from "./Button";
import { cn } from "./cn";

type SheetProps = {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: ReactNode;
  children: ReactNode;
  /** Sticky footer (primary action). */
  footer?: ReactNode;
  /** `sheet`: bottom sheet on mobile, centered dialog on desktop. `fullscreen`: media viewer. */
  variant?: "sheet" | "fullscreen";
};

/**
 * Modal surface built on native <dialog> (focus trap, Esc, inert page).
 * One of the few places where a border + elevation is a real frontier.
 */
export function Sheet({ open, onClose, title, description, children, footer, variant = "sheet" }: SheetProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const descId = useId();

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    } else if (!open && dialog.open) {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    }
  }, [open]);

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      aria-describedby={description ? descId : undefined}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClick={(event) => {
        // Click on the backdrop (the dialog element itself) closes.
        if (event.target === ref.current) onClose();
      }}
      className={cn(
        "m-0 max-h-none max-w-none bg-transparent p-0 text-text-primary backdrop:bg-overlay",
        "open:flex open:items-end open:justify-center",
        variant === "sheet"
          ? "h-dvh w-full lg:open:items-center"
          : "h-dvh w-full open:items-stretch",
      )}
    >
      {open && (
        <div
          className={cn(
            "flex min-w-0 flex-col border border-border-strong bg-surface-elevated shadow-sheet",
            variant === "sheet"
              ? "max-h-[92dvh] w-full rounded-t-sheet border-b-0 pb-safe lg:max-h-[80dvh] lg:w-reading lg:rounded-sheet lg:border-b lg:pb-0"
              : "h-full w-full rounded-none border-0",
          )}
        >
          <header className="flex min-h-14 shrink-0 items-center gap-2 border-b border-border-subtle pr-2 pl-4 lg:pl-6">
            <div className="flex min-w-0 flex-1 flex-col">
              <h2 id={titleId} className="truncate text-title font-semibold tracking-tight">
                {title}
              </h2>
              {description && (
                <p id={descId} className="truncate text-meta text-text-muted">
                  {description}
                </p>
              )}
            </div>
            <IconButton label="Cerrar" onClick={onClose}>
              <X aria-hidden="true" className="size-5" strokeWidth={1.5} />
            </IconButton>
          </header>
          <div className="min-h-0 min-w-0 flex-1 overflow-y-auto overscroll-contain">{children}</div>
          {footer && (
            <footer className="flex shrink-0 items-center justify-end gap-2 border-t border-border-subtle px-4 py-3 lg:px-6">
              {footer}
            </footer>
          )}
        </div>
      )}
    </dialog>
  );
}
