import type { ChatDelta, ChatItem } from "./types";

/** From the end: what changes is almost always the newest. */
function lastIndex(items: ChatItem[], matches: (item: ChatItem) => boolean): number {
  let index = items.length - 1;
  while (index >= 0 && !matches(items[index])) index -= 1;
  return index;
}

/** Inserts or replaces an item. Older revisions of a known item are ignored. */
export function upsert(items: ChatItem[], next: ChatItem): ChatItem[] {
  const index = items.findIndex((item) => item.id === next.id);
  if (index >= 0) {
    if (items[index].rev > next.rev) return items;
    const copy = items.slice();
    copy[index] = next;
    return copy;
  }
  const at = lastIndex(items, (item) => item.pos < next.pos) + 1;
  return [...items.slice(0, at), next, ...items.slice(at)];
}

export function lastRequest(items: ChatItem[]): ChatItem | undefined {
  return items[lastIndex(items, (item) => item.kind === "user")];
}

/** Appends streamed text. Returns null when a piece is missing and a reload is needed. */
export function append(items: ChatItem[], delta: ChatDelta): ChatItem[] | null {
  const index = lastIndex(items, (item) => item.id === delta.id);
  if (index < 0) return null;
  const item = items[index];
  if (delta.rev <= item.rev) return items;
  if (item.body.length !== delta.offset) return null;
  const copy = items.slice();
  copy[index] = { ...item, body: item.body + delta.text, rev: delta.rev };
  return copy;
}

/**
 * Splits Markdown at blank lines outside code fences, so that while an answer streams only its
 * last block is parsed again.
 */
export function blocks(markdown: string): string[] {
  const out: string[] = [];
  let current: string[] = [];
  let fence = "";
  for (const line of markdown.split("\n")) {
    const inside = fence !== "";
    const mark = /^ {0,3}(`{3,}|~{3,})/.exec(line)?.[1];
    if (mark && !inside) fence = mark;
    else if (mark && mark[0] === fence[0] && mark.length >= fence.length) fence = "";
    const afterBlank = current.length > 0 && current[current.length - 1].trim() === "";
    // Indented lines and list items may continue the block above the blank line.
    const continues = line.trim() === "" || /^(\s|[-*+] |\d+[.)] )/.test(line);
    if (!inside && afterBlank && !continues) {
      out.push(current.join("\n"));
      current = [];
    }
    current.push(line);
  }
  if (current.length > 0) out.push(current.join("\n"));
  return out;
}
