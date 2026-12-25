import { X } from "lucide-react";
import { IconButton } from "@/ui/Button";
import { cn } from "@/ui/cn";
import { Sheet } from "@/ui/Sheet";
import { SkeletonBar } from "@/ui/States";
import { chatApi } from "./api";
import type { Attached } from "./images";

function Thumbnail({ id, name, onView, className }: { id: string; name: string; onView: (id: string) => void; className: string }) {
  return (
    <button
      type="button"
      aria-label={`Ver ${name}`}
      onClick={() => onView(id)}
      className="shrink-0 overflow-hidden rounded-control border border-border-strong bg-surface-subtle text-meta text-text-muted"
    >
      {/* A fixed size: the conversation does not move when it arrives. */}
      <img src={chatApi.imageUrl(id)} alt={name} loading="lazy" className={cn("object-cover object-top", className)} />
    </button>
  );
}

/** The images of a message that was sent. */
export function SentImages({ ids, faded, onView }: { ids: string[]; faded?: boolean; onView: (id: string) => void }) {
  return (
    <div className={cn("ml-auto flex w-fit max-w-[85%] flex-wrap justify-end gap-2", faded && "opacity-60")}>
      {ids.map((id, index) => (
        <Thumbnail key={id} id={id} name={`imagen ${index + 1}`} onView={onView} className="size-28" />
      ))}
    </div>
  );
}

/** The ones that will go with the message being written. */
export function AttachedImages({ images, onView }: { images: Attached; onView: (id: string) => void }) {
  const { ids, pending, error } = images;
  return (
    <>
      {(ids.length > 0 || pending > 0) && (
        <ul aria-label="Imágenes adjuntas" className="flex flex-wrap gap-2">
          {ids.map((id, index) => (
            <li key={id} className="flex items-center">
              <Thumbnail id={id} name={`imagen ${index + 1}`} onView={onView} className="size-11" />
              <IconButton label={`Quitar imagen ${index + 1}`} onClick={() => images.remove(id)}>
                <X aria-hidden="true" className="size-4" strokeWidth={1.5} />
              </IconButton>
            </li>
          ))}
          {Array.from({ length: pending }, (_, index) => (
            <li key={index} role="status" aria-label="Subiendo imagen">
              <SkeletonBar className="size-11" />
            </li>
          ))}
        </ul>
      )}
      {error && (
        <p role="alert" className="text-dense text-signal-fail lg:text-meta">
          {error}
        </p>
      )}
    </>
  );
}

/** As wide as the screen: a long capture is read by scrolling. */
export function ImageSheet({ id, onClose }: { id: string | null; onClose: () => void }) {
  return (
    <Sheet variant="fullscreen" open={id !== null} onClose={onClose} title="Imagen">
      {id && <img src={chatApi.imageUrl(id)} alt="Imagen ampliada" className="mx-auto w-full max-w-reading" />}
    </Sheet>
  );
}
