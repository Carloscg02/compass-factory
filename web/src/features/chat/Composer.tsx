import { ArrowUp, ImagePlus, Square } from "lucide-react";
import { useLayoutEffect, useRef, type ClipboardEvent, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "@/ui/cn";
import { IconButton } from "@/ui/Button";
import { AttachedImages } from "./Images";
import { MAX_IMAGES, type Attached } from "./images";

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
  images,
  canSee,
  onView,
  note,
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
  images: Attached;
  /** Whether the agent can be shown images. Undefined while it is not known. */
  canSee: boolean | undefined;
  onView: (image: string) => void;
  /** What to know before sending. */
  note?: ReactNode;
}) {
  const field = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const count = images.ids.length;
  const wrong =
    count > 0 && canSee === false
      ? "Este agente no puede ver imágenes. Quítalas para enviar el mensaje."
      : count > MAX_IMAGES
        ? `Caben ${MAX_IMAGES} imágenes en un mensaje. Quita ${count - MAX_IMAGES} para enviarlo.`
        : null;
  const unknown = count > 0 && canSee === undefined;
  const written = draft.trim() !== "" || count > 0;
  const ready = written && !wrong && !unknown && images.pending === 0 && !blocked && !running;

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

  function onPaste(event: ClipboardEvent) {
    const pictures = [...event.clipboardData.files].filter(({ type }) => type.startsWith("image/"));
    // Copying from a document gives its text and a picture of it: the text is what is wanted.
    if (!canSee || pictures.length === 0 || event.clipboardData.getData("text/plain")) return;
    event.preventDefault();
    images.add(pictures);
  }

  return (
    <div className="shrink-0 border-t border-border-subtle bg-surface pb-safe pl-safe pr-safe">
      {actions && <div className="mx-auto flex max-w-reading flex-wrap gap-2 px-4 pt-2.5 lg:px-6">{actions}</div>}
      <div className="mx-auto flex max-w-reading flex-col gap-2 px-4 pt-2.5 empty:hidden lg:px-6">
        {note}
        <AttachedImages images={images} onView={onView} />
        {wrong && (
          <p role="alert" className="text-dense text-signal-fail lg:text-meta">
            {wrong}
          </p>
        )}
        {unknown && (
          <p role="status" className="text-dense text-text-muted lg:text-meta">
            Comprobando si el agente ve imágenes…
          </p>
        )}
      </div>
      <div className="mx-auto flex max-w-reading items-end gap-2 px-4 py-2.5 lg:px-6">
        {canSee && (
          <>
            <input
              ref={picker}
              type="file"
              accept="image/*"
              multiple
              hidden
              data-testid="image-picker"
              onChange={(event) => {
                images.add([...(event.target.files ?? [])]);
                // The same file can be chosen again after removing it.
                event.target.value = "";
              }}
            />
            <IconButton label="Adjuntar imágenes" onClick={() => picker.current?.click()} className="lg:size-11">
              <ImagePlus aria-hidden="true" className="size-5" strokeWidth={1.5} />
            </IconButton>
          </>
        )}
        <textarea
          ref={field}
          rows={1}
          aria-label="Mensaje"
          value={draft}
          autoFocus={autoFocus && !isTouch()}
          onChange={(event) => onDraft(event.target.value)}
          onKeyDown={onKeyDown}
          onPaste={onPaste}
          placeholder="Escribe tu mensaje…"
          // text-title is 17px: below 16px iOS zooms the page when the field gets focus.
          className="max-h-40 min-h-touch min-w-0 flex-1 resize-none rounded-control border border-border-strong bg-surface-subtle px-3 py-2.5 text-title text-text-primary placeholder:text-text-muted lg:text-dense"
        />
        {running ? (
          // Two buttons, each with its key: as one, what is pressed to send could stop the answer.
          <IconButton key="stop" label="Detener" onClick={onStop} className="border border-border-strong text-text-primary lg:size-11">
            <Square aria-hidden="true" className="size-4" strokeWidth={1.5} />
          </IconButton>
        ) : (
          <IconButton
            key="send"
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
