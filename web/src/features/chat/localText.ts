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
export const reviewName = (draftId: string) => `review.${draftId}`;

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

/** The kept text, up to date while this page changes it. */
export const useLocal = (name: string) => useSyncExternalStore(watch, () => readLocal(name));
