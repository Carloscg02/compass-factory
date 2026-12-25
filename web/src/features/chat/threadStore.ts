import { EventStream, type EventStreamStatus } from "@/realtime/eventStream";
import { ApiError } from "@/api/client";
import { chatApi, chatErrorMessage } from "./api";
import { readLocal, writeLocal } from "./localText";
import { append, upsert } from "./model";
import type { ChatDelta, ChatItem, ChatThread, DraftMode } from "./types";

export interface Outgoing {
  clientId: string;
  text: string;
  images: string[];
  error: string | null;
  /** Set when it is not a message but a request for a backlog item. */
  draft?: DraftMode;
}

const REQUEST: Record<DraftMode, string> = { create: "Crear ficha", update: "Actualizar ficha" };

export interface ThreadState {
  /** `gone`: it was deleted, here or on another screen. */
  phase: "loading" | "error" | "ready" | "gone";
  error: string | null;
  thread: ChatThread | null;
  items: ChatItem[];
  more: boolean;
  outgoing: Outgoing | null;
  connection: EventStreamStatus;
}

/** The server pings every 15 s. Longer silence means the connection is dead but looks open. */
const SILENCE_MS = 40_000;

const INITIAL: ThreadState = {
  phase: "loading",
  error: null,
  thread: null,
  items: [],
  more: false,
  outgoing: null,
  connection: "connecting",
};

const isGone = (error: unknown) => error instanceof ApiError && error.status === 404;

/**
 * One open thread: loads it, follows it live and catches up after any cut.
 *
 * It lives outside React so that dozens of pieces per second cost one render per frame.
 */
export class ThreadStore {
  readonly id: string;
  private readonly onFailure: () => void;
  private state = INITIAL;
  private readonly listeners = new Set<() => void>();
  private stream: EventStream | null = null;
  private queue: { type: string; data: unknown }[] = [];
  private frame = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private watchdog: ReturnType<typeof setInterval> | undefined;
  private heardAt = Date.now();
  private stopped = true;
  /** Nobody is looking: nothing is received, and nothing is confirmed as seen. */
  private paused = false;
  private loadingOlder = false;

  /** `onFailure` lets the page react to what any request can reveal, like an expired session. */
  constructor(id: string, onFailure: () => void = () => undefined) {
    this.id = id;
    this.onFailure = onFailure;
    this.state = { ...INITIAL, outgoing: this.restoreOutgoing() };
  }

  /** A message whose arrival was never confirmed is still here after a reload. */
  private restoreOutgoing(): Outgoing | null {
    try {
      const saved = JSON.parse(readLocal(`outgoing.${this.id}`)) as Partial<Outgoing> | null;
      if (typeof saved?.clientId !== "string" || typeof saved.text !== "string") return null;
      const { clientId, text, draft } = saved;
      const images = Array.isArray(saved.images) ? saved.images : [];
      return { clientId, text, images, draft, error: "No se pudo confirmar el envío." };
    } catch {
      return null;
    }
  }

  private setOutgoing(outgoing: Outgoing): void {
    writeLocal(`outgoing.${this.id}`, JSON.stringify(outgoing));
    this.set({ outgoing });
  }

  private clearOutgoing(): void {
    // The thread may have been opened again meanwhile, and be holding a newer message.
    if (this.restoreOutgoing()?.clientId === this.state.outgoing?.clientId) {
      writeLocal(`outgoing.${this.id}`, "");
    }
    this.set({ outgoing: null });
  }

  getState = () => this.state;

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  private set(patch: Partial<ThreadState>): void {
    this.state = { ...this.state, ...patch };
    this.listeners.forEach((listener) => listener());
  }

  start(): () => void {
    this.stopped = false;
    void this.load();
    const wake = () => {
      if (document.visibilityState === "visible") this.reconnect();
      else this.pause();
    };
    document.addEventListener("visibilitychange", wake);
    window.addEventListener("online", wake);
    window.addEventListener("pageshow", wake);
    this.watchdog = setInterval(() => {
      if (Date.now() - this.heardAt > SILENCE_MS) wake();
      if (this.state.connection === "reconnecting") void this.check();
    }, 5000);
    return () => {
      this.stopped = true;
      document.removeEventListener("visibilitychange", wake);
      window.removeEventListener("online", wake);
      window.removeEventListener("pageshow", wake);
      clearInterval(this.watchdog);
      this.dropQueue();
      this.stream?.close();
      this.stream = null;
    };
  }

  private dropQueue(): void {
    cancelAnimationFrame(this.frame);
    clearTimeout(this.timer);
    this.frame = 0;
    this.queue = [];
  }

  private pause(): void {
    if (!this.stream) return;
    this.paused = true;
    this.stream.close();
  }

  /** The stream goes on from the last revision it saw. */
  private reconnect(): void {
    this.heardAt = Date.now();
    if (this.stream) {
      if (this.paused) this.stream.start();
      else this.stream.reconnectNow();
      this.paused = false;
      void this.check();
    }
    else if (this.state.phase === "error") void this.load();
  }

  load = async (): Promise<void> => {
    this.stream?.close();
    this.stream = null;
    this.dropQueue();
    if (this.state.phase !== "ready") this.set({ phase: "loading", error: null });
    try {
      const page = await chatApi.page(this.id);
      if (this.stopped) return;
      this.set({ phase: "ready", thread: page.thread, items: page.items, more: page.more, error: null });
      this.settle();
      this.open(page.rev);
    } catch (error) {
      if (this.stopped) return;
      if (isGone(error)) this.leave();
      else this.set({ phase: "error", error: chatErrorMessage(error) });
      this.onFailure();
    }
  };

  /** Nothing else will come: a deleted thread is not waited for. */
  private leave(): void {
    this.stream?.close();
    this.stream = null;
    this.dropQueue();
    this.set({ phase: "gone", items: [], thread: null });
  }

  /** The browser hides why a stream was refused, so after a cut it has to be asked. */
  private async check(): Promise<void> {
    try {
      await chatApi.page(this.id, 0);
    } catch (error) {
      if (!this.stopped && isGone(error)) {
        this.leave();
        this.onFailure();
      }
    }
  }

  private open(rev: number): void {
    this.heardAt = Date.now();
    this.stream = new EventStream({
      url: chatApi.eventsUrl(this.id),
      eventNames: ["item", "delta", "thread", "ping", "deleted"],
      buildResumeUrl: (base, last) => `${base}?since=${last ?? rev}`,
      onStatusChange: (connection) => {
        if (!this.stopped) this.set({ connection });
      },
      onEvent: ({ type, data }) => {
        this.heardAt = Date.now();
        if (type === "ping") return;
        if (type === "deleted") {
          this.leave();
          this.onFailure();
          return;
        }
        this.queue.push({ type, data });
        if (this.frame) return;
        // One render per frame, however many pieces arrive. Hidden pages get no frames.
        this.frame = requestAnimationFrame(this.drain);
        this.timer = setTimeout(this.drain, 250);
      },
    });
    this.paused = document.visibilityState !== "visible";
    if (!this.paused) this.stream.start();
  }

  private drain = (): void => {
    cancelAnimationFrame(this.frame);
    clearTimeout(this.timer);
    this.frame = 0;
    const events = this.queue;
    this.queue = [];
    let { items, thread } = this.state;
    for (const { type, data } of events) {
      if (type === "item") items = upsert(items, data as ChatItem);
      else if (type === "thread") thread = data as ChatThread;
      else if (type === "delta") {
        const next = append(items, data as ChatDelta);
        if (next === null) {
          void this.load();
          return;
        }
        items = next;
      }
    }
    this.set({ items, thread });
    this.settle();
    const ended = thread?.status === "idle" && events.some(({ type }) => type === "thread");
    // The service sends a notice of every answer that no page confirms.
    if (ended && document.visibilityState === "visible") void chatApi.seen(this.id).catch(() => undefined);
  };

  /** The outgoing copy disappears once the server's own copy is here. */
  private settle(): void {
    const { outgoing, items } = this.state;
    if (outgoing && items.some((item) => item.client_id === outgoing.clientId)) {
      this.clearOutgoing();
    }
  }

  send = (text: string, images: string[] = [], clientId: string = crypto.randomUUID()): Promise<void> =>
    this.deliver({ clientId, text, images });

  /** Asks the agent to write a backlog item with what was said. Nothing is saved yet. */
  propose = (draft: DraftMode): Promise<void> =>
    this.deliver({ clientId: crypto.randomUUID(), text: REQUEST[draft], images: [], draft });

  private async deliver(message: Omit<Outgoing, "error">): Promise<void> {
    const { clientId, text, images, draft } = message;
    this.setOutgoing({ ...message, error: null });
    try {
      const item = draft
        ? await chatApi.propose(this.id, clientId, draft)
        : await chatApi.send(this.id, clientId, text, images);
      const { items, more } = this.state;
      // It had arrived long ago and is above what is loaded: scrolling up will bring it in order.
      if (more && items.length > 0 && item.pos < items[0].pos) this.clearOutgoing();
      else this.set({ items: upsert(items, item) });
      this.settle();
    } catch (error) {
      this.settle();
      if (this.state.outgoing?.clientId === clientId && !this.stopped) {
        this.setOutgoing({ ...message, error: chatErrorMessage(error) });
      }
      this.onFailure();
    }
  }

  /** Same client id: if the first attempt did arrive, the server answers with that message. */
  resend = (): void => {
    const { outgoing } = this.state;
    if (!outgoing) return;
    const { clientId, text, images, draft } = outgoing;
    void this.deliver({ clientId, text, images, draft });
  };

  /** Gives up sending. Returns what there was to go on writing, if it was written by hand. */
  discard = (): { text: string; images: string[] } => {
    const { outgoing } = this.state;
    this.clearOutgoing();
    return outgoing && !outgoing.draft ? outgoing : { text: "", images: [] };
  };

  cancel = async (): Promise<void> => {
    // If it does not arrive the button is still there to press again.
    await chatApi.cancel(this.id).catch(this.onFailure);
  };

  older = async (): Promise<void> => {
    const first = this.state.items[0];
    if (this.loadingOlder || !this.state.more || !first) return;
    this.loadingOlder = true;
    try {
      const page = await chatApi.page(this.id, first.pos);
      const known = new Set(this.state.items.map((item) => item.id));
      this.set({
        items: [...page.items.filter((item) => !known.has(item.id)), ...this.state.items],
        more: page.more,
      });
    } catch {
      // Reaching the top again retries.
      this.onFailure();
    } finally {
      this.loadingOlder = false;
    }
  };
}
