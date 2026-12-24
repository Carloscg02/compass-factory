import { useSyncExternalStore } from "react";

const watchers = new Set<() => void>();
const watch = (watcher: () => void) => {
  watchers.add(watcher);
  return () => void watchers.delete(watcher);
};

/** Text kept in this browser, so that a reload or iOS discarding the page does not lose it. */
export function readLocal(name: string): string {
  try {
    return localStorage.getItem(`kband.chat.${name}`) ?? "";
  } catch {
    return "";
  }
}

/** Where the corrections to a proposal wait until they are saved. */
export function reviewName(draft: { id: string; thread_id: string }): string {
  // Until spec 51 the thread was not in the name. What was kept then is still used.
  const old = `review.${draft.id}`;
  return readLocal(old) ? old : `review.${draft.thread_id}.${draft.id}`;
}

/** An empty text removes the entry. */
export function writeLocal(name: string, text: string): void {
  try {
    if (text) localStorage.setItem(`kband.chat.${name}`, text);
    else localStorage.removeItem(`kband.chat.${name}`);
  } catch {
    /* Storage blocked or full: the text lives only in memory. */
  }
  watchers.forEach((watcher) => watcher());
}

/** Everything kept about a thread that no longer exists. */
export function forgetThread(id: string): void {
  // An address written by hand could match what belongs to others.
  if (!/^[0-9a-f]{32}$/.test(id)) return;
  try {
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith("kband.chat.") && key.includes(id)) localStorage.removeItem(key);
    }
  } catch {
    /* Storage blocked: there is nothing to forget. */
  }
}

/** The kept text, up to date while this page changes it. */
export const useLocal = (name: string) => useSyncExternalStore(watch, () => readLocal(name));
