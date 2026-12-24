import { describe, expect, it } from "vitest";
import { append, blocks, lastRequest, upsert } from "@/features/chat/model";
import type { ChatItem } from "@/features/chat/types";

const item = (id: string, pos: number, rev: number, body = ""): ChatItem => ({
  id, pos, rev, body, kind: "text", status: "open", client_id: null, thread_id: "a".repeat(32), data: {},
});

describe("chat model", () => {
  it("keeps order by position and ignores stale revisions", () => {
    let items = upsert([item("a", 1, 1), item("c", 3, 3)], item("b", 2, 4));
    expect(items.map((i) => i.id)).toEqual(["a", "b", "c"]);
    items = upsert(items, item("b", 2, 2, "viejo"));
    expect(items[1].body).toBe("");
    expect(upsert([], item("a", 1, 1))).toHaveLength(1);
  });

  it("adds text that follows, counting emojis like the server", () => {
    const base = [item("a", 1, 5, "hola 🙂")];
    expect(append(base, { id: "a", offset: 7, text: "!", rev: 6 })?.[0].body).toBe("hola 🙂!");
  });

  it("ignores a repeated piece and asks for a reload when one is missing", () => {
    const base = [item("a", 1, 5, "hola 🙂")];
    expect(append(base, { id: "a", offset: 0, text: "hola", rev: 5 })).toBe(base);
    expect(append(base, { id: "a", offset: 9, text: "x", rev: 7 })).toBeNull();
    expect(append(base, { id: "z", offset: 0, text: "x", rev: 7 })).toBeNull();
  });

  it("splits Markdown without breaking a code fence nor losing anything", () => {
    const text = "Uno\n\n```py\na = 1\n\nb = 2\n```\n\n- x\n\n- y\n\nFin";
    const parts = blocks(text);
    expect(parts.join("\n")).toBe(text);
    expect(parts.some((p) => p.includes("a = 1") && p.includes("b = 2"))).toBe(true);
    expect(parts.some((p) => p.includes("- x") && p.includes("- y"))).toBe(true);
    expect(blocks("Uno\n\nDos\n\nTres").slice(0, 2)).toEqual(blocks("Uno\n\nDos\n\nTres y más").slice(0, 2));
  });

  it("finds the last thing the person wrote", () => {
    expect(lastRequest([])).toBeUndefined();
    expect(lastRequest([{ ...item("a", 1, 1, "hola"), kind: "user" }, item("b", 2, 2, "sí")])?.body).toBe("hola");
  });
});
