import type { RealtimeEvent } from "./events";

export type EventStreamStatus = "connecting" | "live" | "reconnecting" | "closed";

export interface EventSourceLike {
  readyState: number;
  addEventListener(type: string, listener: (event: MessageEvent<string> | Event) => void): void;
  removeEventListener(type: string, listener: (event: MessageEvent<string> | Event) => void): void;
  close(): void;
}

export interface EventStreamOptions {
  url: string;
  eventNames: readonly string[];
  buildResumeUrl?: (baseUrl: string, lastEventId: string | null) => string;
  onEvent: (event: RealtimeEvent) => void;
  onStatusChange?: (status: EventStreamStatus) => void;
  createEventSource?: (url: string) => EventSourceLike;
  random?: () => number;
  setTimer?: (callback: () => void, delayMs: number) => ReturnType<typeof setTimeout>;
  clearTimer?: (timerId: ReturnType<typeof setTimeout>) => void;
}

const BASE_BACKOFF_MS = 1000;
const MAX_BACKOFF_MS = 30_000;
const EVENT_SOURCE_CLOSED = 2;

export function buildGlobalEventsResumeUrl(baseUrl: string, lastEventId: string | null): string {
  if (!lastEventId) return baseUrl;
  const trimmed = lastEventId.trim();
  if (!/^\d+$/.test(trimmed)) return baseUrl;
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed) || parsed <= 0) return baseUrl;
  const separator = baseUrl.includes("?") ? "&" : "?";
  return `${baseUrl}${separator}since=${parsed}`;
}

export function buildTaskStreamResumeUrl(baseUrl: string, lastEventId: string | null): string {
  if (!lastEventId) return baseUrl;
  const trimmed = lastEventId.trim();
  let sinceEvent = 0;
  let sinceLog = 0;

  if (trimmed.includes("|")) {
    for (const part of trimmed.split("|")) {
      if (part.startsWith("evt:") && /^\d+$/.test(part.slice(4))) {
        sinceEvent = Math.max(sinceEvent, Number(part.slice(4)));
      } else if (part.startsWith("log:") && /^\d+$/.test(part.slice(4))) {
        sinceLog = Math.max(sinceLog, Number(part.slice(4)));
      }
    }
  } else if (/^\d+$/.test(trimmed)) {
    sinceEvent = Number(trimmed);
  }

  if (sinceEvent <= 0 && sinceLog <= 0) return baseUrl;
  const separator = baseUrl.includes("?") ? "&" : "?";
  return `${baseUrl}${separator}since_event=${sinceEvent}&since_log=${sinceLog}`;
}

function parseEventData(raw: unknown): unknown {
  if (typeof raw !== "string") return raw;
  try {
    return JSON.parse(raw) as unknown;
  } catch {
    return raw;
  }
}

export class EventStream {
  private readonly options: EventStreamOptions;
  private readonly buildResumeUrl: (baseUrl: string, lastEventId: string | null) => string;
  private readonly createEventSource: (url: string) => EventSourceLike;
  private readonly random: () => number;
  private readonly setTimer: (callback: () => void, delayMs: number) => ReturnType<typeof setTimeout>;
  private readonly clearTimer: (timerId: ReturnType<typeof setTimeout>) => void;
  private readonly uniqueEventNames: readonly string[];

  private source: EventSourceLike | null = null;
  private detachListeners: (() => void) | null = null;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private attempt = 0;
  private lastEventId: string | null = null;
  private status: EventStreamStatus = "closed";
  private closed = false;

  constructor(options: EventStreamOptions) {
    this.options = options;
    this.buildResumeUrl = options.buildResumeUrl ?? ((baseUrl) => baseUrl);
    this.createEventSource =
      options.createEventSource ?? ((url) => new EventSource(url, { withCredentials: true }));
    this.random = options.random ?? Math.random;
    this.setTimer = options.setTimer ?? ((cb, ms) => globalThis.setTimeout(cb, ms));
    this.clearTimer = options.clearTimer ?? ((id) => globalThis.clearTimeout(id));
    this.uniqueEventNames = Array.from(new Set([...options.eventNames, "message"]));
  }

  start(): void {
    this.closed = false;
    this.openConnection("connecting");
  }

  reconnectNow(): void {
    if (this.closed) return;
    this.clearRetryTimer();
    this.teardownSource();
    this.openConnection("reconnecting");
  }

  close(): void {
    this.closed = true;
    this.clearRetryTimer();
    this.teardownSource();
    this.setStatus("closed");
  }

  getLastEventId(): string | null {
    return this.lastEventId;
  }

  private setStatus(next: EventStreamStatus): void {
    if (this.status === next) return;
    this.status = next;
    this.options.onStatusChange?.(next);
  }

  private clearRetryTimer(): void {
    if (this.retryTimer !== null) {
      this.clearTimer(this.retryTimer);
      this.retryTimer = null;
    }
  }

  private teardownSource(): void {
    if (this.detachListeners) {
      this.detachListeners();
      this.detachListeners = null;
    }
    if (this.source) {
      this.source.close();
      this.source = null;
    }
  }

  private openConnection(initialStatus: "connecting" | "reconnecting"): void {
    if (this.closed) return;
    this.teardownSource();
    this.setStatus(initialStatus);

    const targetUrl = this.buildResumeUrl(this.options.url, this.lastEventId);
    const es = this.createEventSource(targetUrl);
    this.source = es;

    const onOpen = () => {
      if (this.closed || this.source !== es) return;
      this.attempt = 0;
      this.setStatus("live");
    };

    const onError = () => {
      if (this.closed || this.source !== es) return;
      this.setStatus("reconnecting");
      if (es.readyState === EVENT_SOURCE_CLOSED) {
        this.teardownSource();
        this.scheduleReconnect();
      }
    };

    const onMessage = (event: MessageEvent<string> | Event) => {
      if (this.closed || this.source !== es) return;
      const msg = event as MessageEvent<string>;
      const eventId = typeof msg.lastEventId === "string" && msg.lastEventId ? msg.lastEventId : null;
      if (eventId) {
        this.lastEventId = eventId;
      }
      this.attempt = 0;
      this.setStatus("live");
      this.options.onEvent({
        type: event.type,
        id: eventId,
        data: parseEventData(msg.data),
      });
    };

    es.addEventListener("open", onOpen);
    es.addEventListener("error", onError);
    for (const eventName of this.uniqueEventNames) {
      es.addEventListener(eventName, onMessage);
    }

    this.detachListeners = () => {
      es.removeEventListener("open", onOpen);
      es.removeEventListener("error", onError);
      for (const eventName of this.uniqueEventNames) {
        es.removeEventListener(eventName, onMessage);
      }
    };
  }

  private scheduleReconnect(): void {
    if (this.closed || this.retryTimer !== null) return;
    const baseDelay = Math.min(MAX_BACKOFF_MS, BASE_BACKOFF_MS * 2 ** this.attempt);
    const jitterFactor = 0.8 + this.random() * 0.4;
    const delayMs = Math.round(baseDelay * jitterFactor);
    this.attempt += 1;

    this.retryTimer = this.setTimer(() => {
      this.retryTimer = null;
      this.openConnection("reconnecting");
    }, delayMs);
  }
}
