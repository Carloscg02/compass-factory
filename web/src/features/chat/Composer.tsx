import { ArrowUp, Square } from "lucide-react";
import { useLayoutEffect, useRef, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "@/ui/cn";
import { IconButton } from "@/ui/Button";

const isTouch = () => window.matchMedia?.("(pointer: coarse)").matches ?? false;

export function Composer({
  draft,
  onDraft,
  onSend,
  onStop,
  running,
  blocked,
  autoFocus,
  actions,
}: {
  draft: string;
  onDraft: (text: string) => void;
  onSend: () => void;
  onStop: () => void;
  running: boolean;
  blocked: boolean;
  autoFocus?: boolean;
  /** Buttons above the message box. */
  actions?: ReactNode;
}) {
  const field = useRef<HTMLTextAreaElement>(null);
  const ready = draft.trim() !== "" && !blocked && !running;

  useLayoutEffect(() => {
    const el = field.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight + 2}px`;
  }, [draft]);

  function onKeyDown(event: KeyboardEvent) {
    // On a phone Enter writes a new line; sending is the button.
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing || isTouch()) return;
    event.preventDefault();
    if (ready) onSend();
  }

  return (
    <div className="shrink-0 border-t border-border-subtle bg-surface pb-safe pl-safe pr-safe">
      {actions && <div className="mx-auto flex max-w-reading flex-wrap gap-2 px-4 pt-2.5 lg:px-6">{actions}</div>}
      <div className="mx-auto flex max-w-reading items-end gap-2 px-4 py-2.5 lg:px-6">
        <textarea
          ref={field}
          rows={1}
          aria-label="Mensaje"
          value={draft}
          autoFocus={autoFocus && !isTouch()}
          onChange={(event) => onDraft(event.target.value)}
          onKeyDown={onKeyDown}
          placeholder="Pregunta sobre el repo…"
          // text-title is 17px: below 16px iOS zooms the page when the field gets focus.
          className="max-h-40 min-h-touch min-w-0 flex-1 resize-none rounded-control border border-border-strong bg-surface-subtle px-3 py-2.5 text-title text-text-primary placeholder:text-text-muted lg:text-dense"
        />
        {running ? (
          <IconButton label="Detener" onClick={onStop} className="border border-border-strong text-text-primary lg:size-11">
            <Square aria-hidden="true" className="size-4" strokeWidth={1.5} />
          </IconButton>
        ) : (
          <IconButton
            label="Enviar"
            disabled={!ready}
            onClick={onSend}
            className={cn(
              "bg-accent-primary text-accent-contrast hover:bg-accent-primary hover:text-accent-contrast hover:opacity-90 lg:size-11",
              "disabled:pointer-events-none disabled:opacity-40",
            )}
          >
            <ArrowUp aria-hidden="true" className="size-5" strokeWidth={1.5} />
          </IconButton>
        )}
      </div>
    </div>
  );
}
