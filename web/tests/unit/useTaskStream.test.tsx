import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import { RealtimeProvider, useRealtimeEvents } from "@/realtime/RealtimeProvider";
import type { EventSourceLike } from "@/realtime/eventStream";
import { useTaskStream } from "@/realtime/useTaskStream";
import { server } from "./msw/server";

class MockEventSource implements EventSourceLike {
  static instances: MockEventSource[] = [];
  readonly url: string;
  readyState = 0;
  closed = false;
  private listeners = new Map<string, Set<(event: MessageEvent<string> | Event) => void>>();

  constructor(url: string) {
    this.url = url;
    MockEventSource.instances.push(this);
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
    this.readyState = 2;
  }

  emitOpen(): void {
    this.readyState = 1;
    for (const fn of this.listeners.get("open") ?? []) {
      fn(new Event("open"));
    }
  }

  emit(type: string, data: unknown, lastEventId = ""): void {
    const evt = new MessageEvent<string>(type, {
      data: JSON.stringify(data),
      lastEventId,
    });
    for (const fn of this.listeners.get(type) ?? []) {
      fn(evt);
    }
  }
}

describe("useTaskStream & RealtimeProvider", () => {
  const OriginalEventSource = globalThis.EventSource;

  beforeEach(() => {
    MockEventSource.instances = [];
    vi.stubGlobal("EventSource", MockEventSource);
  });

  afterEach(() => {
    vi.stubGlobal("EventSource", OriginalEventSource);
  });

  it("opens task stream only when enabled, caps live_log ring buffer at 500 lines, and closes when disabled", () => {
    const { result, rerender } = renderHook(
      ({ enabled }: { enabled: boolean }) => useTaskStream("task-running-003", enabled),
      { initialProps: { enabled: false } },
    );

    expect(MockEventSource.instances).toHaveLength(0);
    expect(result.current.status).toBe("idle");

    rerender({ enabled: true });
    expect(MockEventSource.instances).toHaveLength(1);
    const es = MockEventSource.instances[0];
    expect(es.url).toBe("/api/tasks/task-running-003/stream");

    act(() => {
      es.emitOpen();
      for (let i = 1; i <= 520; i += 1) {
        es.emit(
          "live_log",
          { seq: i, ts: "2026-12-11T08:00:00Z", task_id: "task-running-003", stage_id: "build", stream: "stdout", text: `line-${i}` },
          `evt:0|log:${i}`,
        );
      }
    });

    expect(result.current.status).toBe("live");
    expect(result.current.lines).toHaveLength(500);
    expect(result.current.lines[0]).toBe("line-21");
    expect(result.current.lines[499]).toBe("line-520");

    rerender({ enabled: false });
    expect(es.closed).toBe(true);
    expect(result.current.status).toBe("idle");
    expect(result.current.lines).toEqual([]);
    expect(result.current.events).toEqual([]);
  });

  it("clears buffered lines and events when switching to a different taskId", () => {
    const { result, rerender } = renderHook(
      ({ taskId, enabled }: { taskId: string; enabled: boolean }) => useTaskStream(taskId, enabled),
      { initialProps: { taskId: "task-alpha", enabled: true } },
    );

    expect(MockEventSource.instances).toHaveLength(1);
    const esAlpha = MockEventSource.instances[0];
    expect(esAlpha.url).toBe("/api/tasks/task-alpha/stream");

    act(() => {
      esAlpha.emitOpen();
      esAlpha.emit(
        "live_log",
        { seq: 1, ts: "2026-12-11T08:00:00Z", task_id: "task-alpha", stage_id: "build", stream: "stdout", text: "alpha-line-1" },
        "evt:0|log:1",
      );
      esAlpha.emit(
        "stage_started",
        { event_type: "stage_started", task_id: "task-alpha", stage_id: "build" },
        "evt:1",
      );
    });

    expect(result.current.status).toBe("live");
    expect(result.current.lines).toEqual(["alpha-line-1"]);
    expect(result.current.events).toHaveLength(1);

    rerender({ taskId: "task-beta", enabled: true });

    expect(esAlpha.closed).toBe(true);
    expect(MockEventSource.instances).toHaveLength(2);
    const esBeta = MockEventSource.instances[1];
    expect(esBeta.url).toBe("/api/tasks/task-beta/stream");

    expect(result.current.status).toBe("connecting");
    expect(result.current.lines).toEqual([]);
    expect(result.current.events).toEqual([]);

    act(() => {
      esBeta.emitOpen();
      esBeta.emit(
        "live_log",
        { seq: 1, ts: "2026-12-11T08:01:00Z", task_id: "task-beta", stage_id: "spec", stream: "stdout", text: "beta-line-1" },
        "evt:0|log:1",
      );
    });

    expect(result.current.status).toBe("live");
    expect(result.current.lines).toEqual(["beta-line-1"]);
    expect(result.current.events).toEqual([]);
  });

  it("RealtimeProvider invalidates tasks and discovery queries on SSE events and reconnects on visibility/online", async () => {
    server.use(
      http.get("/api/tasks", () => HttpResponse.json({ tasks: [] })),
      http.get("/api/discovery/sessions", () => HttpResponse.json({ sessions: [] })),
    );

    const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    const onEventSpy = vi.fn();

    function Consumer() {
      useRealtimeEvents(onEventSpy);
      return <div>ok</div>;
    }

    render(
      <QueryClientProvider client={queryClient}>
        <RealtimeProvider>
          <Consumer />
        </RealtimeProvider>
      </QueryClientProvider>,
    );

    expect(MockEventSource.instances).toHaveLength(1);
    const es = MockEventSource.instances[0];
    expect(es.url).toBe("/api/events");

    act(() => {
      es.emitOpen();
      es.emit("stage_completed", { event_type: "stage_completed", task_id: "task-1", stage_id: "spec" }, "1");
      es.emit(
        "discovery_turn_completed",
        { event_type: "discovery_turn_completed", task_id: "disc-9", stage_id: "discovery" },
        "2",
      );
      es.emit(
        "task_approved",
        { event_type: "task_approved", task_id: "task-1", status: "COMPLETED" },
        "3",
      );
    });

    expect(onEventSpy).toHaveBeenCalledTimes(3);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["tasks"] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["task", "task-1"] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["discovery"] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["discovery", "disc-9"] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["backlog"] });

    // visibilitychange to visible triggers reconnectNow + query invalidation
    invalidateSpy.mockClear();
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });

    await waitFor(() => {
      expect(MockEventSource.instances.length).toBeGreaterThanOrEqual(2);
    });
    expect(MockEventSource.instances.at(-1)!.url).toBe("/api/events?since=3");
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["tasks"] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["discovery"] });

    // window online triggers reconnectNow
    const countBeforeOnline = MockEventSource.instances.length;
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    expect(MockEventSource.instances.length).toBe(countBeforeOnline + 1);
  });
});
