import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  buildGlobalEventsResumeUrl,
  buildTaskStreamResumeUrl,
  EventStream,
  type EventSourceLike,
  type EventStreamStatus,
} from "@/realtime/eventStream";
import { KNOWN_SSE_EVENTS } from "@/realtime/events";

class FakeEventSource implements EventSourceLike {
  static instances: FakeEventSource[] = [];
  readonly url: string;
  readyState = 0; // CONNECTING
  private listeners = new Map<string, Set<(event: MessageEvent<string> | Event) => void>>();
  closed = false;

  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
  }

  addEventListener(type: string, listener: (event: MessageEvent<string> | Event) => void): void {
    let set = this.listeners.get(type);
    if (!set) {
      set = new Set();
      this.listeners.set(type, set);
    }
    set.add(listener);
  }

  removeEventListener(type: string, listener: (event: MessageEvent<string> | Event) => void): void {
    this.listeners.get(type)?.delete(listener);
  }

  close(): void {
    this.closed = true;
    this.readyState = 2; // CLOSED
  }

  emitOpen(): void {
    this.readyState = 1; // OPEN
    for (const fn of this.listeners.get("open") ?? []) {
      fn(new Event("open"));
    }
  }

  emitNamed(type: string, data: unknown, lastEventId = ""): void {
    const evt = new MessageEvent<string>(type, {
      data: typeof data === "string" ? data : JSON.stringify(data),
      lastEventId,
    });
    for (const fn of this.listeners.get(type) ?? []) {
      fn(evt);
    }
  }

  emitError(readyState: 0 | 2 = 2): void {
    this.readyState = readyState;
    for (const fn of this.listeners.get("error") ?? []) {
      fn(new Event("error"));
    }
  }
}

describe("buildResumeUrl helpers", () => {
  it("appends ?since= for global stream when lastEventId is positive digits", () => {
    expect(buildGlobalEventsResumeUrl("/api/events", null)).toBe("/api/events");
    expect(buildGlobalEventsResumeUrl("/api/events", "0")).toBe("/api/events");
    expect(buildGlobalEventsResumeUrl("/api/events", "42")).toBe("/api/events?since=42");
  });

  it("parses evt:N|log:M cursor into ?since_event=N&since_log=M", () => {
    expect(buildTaskStreamResumeUrl("/api/tasks/t1/stream", null)).toBe("/api/tasks/t1/stream");
    expect(buildTaskStreamResumeUrl("/api/tasks/t1/stream", "evt:7|log:120")).toBe(
      "/api/tasks/t1/stream?since_event=7&since_log=120",
    );
  });
});

describe("EventStream", () => {
  beforeEach(() => {
    FakeEventSource.instances = [];
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("receives named SSE events and unnamed message events", () => {
    const received: Array<{ type: string; id: string | null; data: unknown }> = [];
    const statuses: EventStreamStatus[] = [];

    const stream = new EventStream({
      url: "/api/events",
      buildResumeUrl: buildGlobalEventsResumeUrl,
      eventNames: KNOWN_SSE_EVENTS,
      createEventSource: (u) => new FakeEventSource(u),
      onEvent: (evt) => received.push(evt),
      onStatusChange: (s) => statuses.push(s),
    });

    stream.start();
    expect(FakeEventSource.instances).toHaveLength(1);
    const es = FakeEventSource.instances[0];
    es.emitOpen();
    es.emitNamed("stage_started", { event_type: "stage_started", task_id: "t-1", stage_id: "build" }, "5");
    es.emitNamed("message", { ping: true }, "6");

    expect(statuses).toEqual(["connecting", "live"]);
    expect(received).toHaveLength(2);
    expect(received[0]).toEqual({
      type: "stage_started",
      id: "5",
      data: { event_type: "stage_started", task_id: "t-1", stage_id: "build" },
    });
    expect(received[1].type).toBe("message");
    stream.close();
  });

  it("reconnects with exponential backoff ±20% jitter up to 30s and appends cursor", () => {
    const statuses: EventStreamStatus[] = [];
    // random() = 0.5 -> jitter factor = 0.8 + 0.5 * 0.4 = 1.0 (exact base backoff)
    const stream = new EventStream({
      url: "/api/events",
      buildResumeUrl: buildGlobalEventsResumeUrl,
      eventNames: KNOWN_SSE_EVENTS,
      createEventSource: (u) => new FakeEventSource(u),
      random: () => 0.5,
      onEvent: () => {},
      onStatusChange: (s) => statuses.push(s),
    });

    stream.start();
    const es1 = FakeEventSource.instances[0];
    es1.emitOpen();
    es1.emitNamed("stage_completed", { task_id: "t-1" }, "12");

    // First disconnect -> 1000ms
    es1.emitError(2);
    expect(statuses.at(-1)).toBe("reconnecting");
    vi.advanceTimersByTime(999);
    expect(FakeEventSource.instances).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(FakeEventSource.instances).toHaveLength(2);
    expect(FakeEventSource.instances[1].url).toBe("/api/events?since=12");

    // Fail again without receiving message -> 2000ms
    FakeEventSource.instances[1].emitError(2);
    vi.advanceTimersByTime(1999);
    expect(FakeEventSource.instances).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(FakeEventSource.instances).toHaveLength(3);

    // Keep failing up to 30s cap: attempt 2=4s, 3=8s, 4=16s, 5=30s
    for (const expectedDelay of [4000, 8000, 16000, 30000, 30000]) {
      const countBefore = FakeEventSource.instances.length;
      FakeEventSource.instances.at(-1)!.emitError(2);
      vi.advanceTimersByTime(expectedDelay - 1);
      expect(FakeEventSource.instances).toHaveLength(countBefore);
      vi.advanceTimersByTime(1);
      expect(FakeEventSource.instances).toHaveLength(countBefore + 1);
    }

    // Receiving an event resets attempt to 0 (next error -> 1000ms)
    FakeEventSource.instances.at(-1)!.emitNamed("task_completed", { task_id: "t-1" }, "19");
    FakeEventSource.instances.at(-1)!.emitError(2);
    const beforeReset = FakeEventSource.instances.length;
    vi.advanceTimersByTime(1000);
    expect(FakeEventSource.instances).toHaveLength(beforeReset + 1);
    expect(FakeEventSource.instances.at(-1)!.url).toBe("/api/events?since=19");

    stream.close();
  });

  it("applies ±20% jitter bounds and supports reconnectNow()", () => {
    const streamMin = new EventStream({
      url: "/api/tasks/t1/stream",
      buildResumeUrl: buildTaskStreamResumeUrl,
      eventNames: KNOWN_SSE_EVENTS,
      createEventSource: (u) => new FakeEventSource(u),
      random: () => 0, // 0.8x
      onEvent: () => {},
    });

    streamMin.start();
    FakeEventSource.instances[0].emitNamed("live_log", { seq: 3, text: "hi" }, "evt:2|log:3");
    FakeEventSource.instances[0].emitError(2);
    vi.advanceTimersByTime(799);
    expect(FakeEventSource.instances).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(FakeEventSource.instances).toHaveLength(2);
    expect(FakeEventSource.instances[1].url).toBe("/api/tasks/t1/stream?since_event=2&since_log=3");

    // reconnectNow closes old and opens new immediately
    streamMin.reconnectNow();
    expect(FakeEventSource.instances).toHaveLength(3);
    expect(FakeEventSource.instances[1].closed).toBe(true);

    streamMin.close();
    expect(FakeEventSource.instances[2].closed).toBe(true);
  });
});
