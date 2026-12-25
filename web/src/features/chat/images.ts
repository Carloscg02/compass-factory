import { useSyncExternalStore } from "react";
import { chatApi, chatErrorMessage } from "./api";
import { readLocal, writeLocal } from "./localText";

/** In one message. The service has the same limit. */
export const MAX_IMAGES = 4;

const MAX_SIDE = 1600;
const MAX_PIXELS = 2_500_000;
const MAX_BYTES = 1_400_000;

class Unreadable extends Error {}

/**
 * Small enough to travel from a phone and still readable. Drawing it again also leaves behind
 * what a photo hides, like the place where it was taken.
 */
export async function shrink(file: Blob): Promise<Blob> {
  const source = await createImageBitmap(file).catch(() => {
    throw new Unreadable();
  });
  const { width, height } = source;
  // By its narrow side: a long capture of a whole page has to keep its letters.
  const scale = Math.min(1, MAX_SIDE / Math.min(width, height), Math.sqrt(MAX_PIXELS / (width * height)));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  const context = canvas.getContext("2d");
  if (!context) throw new Unreadable();
  // JPEG has no transparency, and black text on black would be lost.
  context.fillStyle = "white";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(source, 0, 0, canvas.width, canvas.height);
  source.close();
  for (const quality of [0.85, 0.6, 0.35]) {
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
    if (blob && blob.size <= MAX_BYTES) return blob;
  }
  throw new Unreadable();
}

/** What is attached to a message that has not been sent. */
interface Box {
  ids: string[];
  /** How many are on their way. */
  pending: number;
  error: string | null;
}

// Outside React: an image goes on uploading while the person looks at another thread.
const boxes = new Map<string, Box>();
const watchers = new Set<() => void>();
const watch = (watcher: () => void) => {
  watchers.add(watcher);
  return () => void watchers.delete(watcher);
};

function read(place: string): Box {
  let box = boxes.get(place);
  if (!box) {
    const ids = readLocal(`images.${place}`).split(" ").filter((id) => /^[0-9a-f]{32}$/.test(id));
    box = { ids: ids.slice(0, MAX_IMAGES), pending: 0, error: null };
    boxes.set(place, box);
  }
  return box;
}

function change(place: string, patch: Partial<Box>): void {
  const box = { ...read(place), ...patch };
  boxes.set(place, box);
  writeLocal(`images.${place}`, box.ids.join(" "));
  watchers.forEach((watcher) => watcher());
}

/** Forgets what is only in memory, as a reload does. */
export const reloadImages = () => boxes.clear();

/** Already uploaded: the ones of a message that comes back to be written again. */
export function attachUploaded(place: string, ids: string[]): void {
  const all = [...new Set([...read(place).ids, ...ids])];
  change(place, { ids: all.slice(0, MAX_IMAGES) });
}

async function attach(place: string, files: File[]): Promise<void> {
  const { ids, pending } = read(place);
  const room = Math.max(0, MAX_IMAGES - ids.length - pending);
  const taken = files.slice(0, room);
  const error = files.length > room ? `Caben ${MAX_IMAGES} imágenes en un mensaje.` : null;
  change(place, { pending: pending + taken.length, error });
  // One at a time: several big photos at once can exhaust the memory of a phone.
  for (const file of taken) {
    try {
      const { id } = await chatApi.upload(await shrink(file));
      change(place, { ids: [...read(place).ids, id] });
    } catch (reason) {
      const why = reason instanceof Unreadable ? "No se pudo leer la imagen." : chatErrorMessage(reason);
      change(place, { error: `${why} No se ha adjuntado.` });
    }
    change(place, { pending: read(place).pending - 1 });
  }
}

export interface Attached extends Box {
  add: (files: File[]) => void;
  remove: (id: string) => void;
  clear: () => void;
}

export function useImages(place: string): Attached {
  const box = useSyncExternalStore(watch, () => read(place));
  return {
    ...box,
    add: (files) => void attach(place, files),
    remove: (id) => change(place, { ids: read(place).ids.filter((other) => other !== id), error: null }),
    clear: () => change(place, { ids: [], error: null }),
  };
}
