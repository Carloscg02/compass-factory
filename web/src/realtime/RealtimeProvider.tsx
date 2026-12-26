import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { queryKeys } from "@/api/keys";
import { KNOWN_SSE_EVENTS, type NotificationSsePayload, type RealtimeEvent } from "./events";
import { buildGlobalEventsResumeUrl, EventStream, type EventStreamStatus } from "./eventStream";
import { RealtimeStatusContext, type RealtimeStatus } from "./status";

type RealtimeListener = (event: RealtimeEvent) => void;

const RealtimeSubscribeContext = createContext<((listener: RealtimeListener) => () => void) | null>(null);
const RealtimeDiscoveryThinkingContext = createContext<ReadonlySet<string>>(new Set());

function mapStreamStatus(status: EventStreamStatus): RealtimeStatus {
  if (status === "closed") return "idle";
  return status;
}

function asNotificationPayload(data: unknown): Partial<NotificationSsePayload> | null {
  if (!data || typeof data !== "object") return null;
  return data as Partial<NotificationSsePayload>;
}

export function useRealtimeEvents(handler: RealtimeListener): void {
  const subscribe = useContext(RealtimeSubscribeContext);
  const handlerRef = useRef<RealtimeListener>(handler);

  useEffect(() => {
    handlerRef.current = handler;
  }, [handler]);

  useEffect(() => {
    if (!subscribe) return;
    return subscribe((event) => {
      handlerRef.current(event);
    });
  }, [subscribe]);
}

export function useDiscoveryThinking(sessionId: string): boolean {
  return useContext(RealtimeDiscoveryThinkingContext).has(sessionId);
}

export function RealtimeProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<RealtimeStatus>("connecting");
  const [thinkingSessions, setThinkingSessions] = useState<ReadonlySet<string>>(() => new Set());
  const listenersRef = useRef<Set<RealtimeListener>>(new Set());

  const subscribe = useCallback((listener: RealtimeListener) => {
    listenersRef.current.add(listener);
    return () => {
      listenersRef.current.delete(listener);
    };
  }, []);

  useEffect(() => {
    const stream = new EventStream({
      url: "/api/events",
      buildResumeUrl: buildGlobalEventsResumeUrl,
      eventNames: KNOWN_SSE_EVENTS,
      onStatusChange: (nextStatus) => {
        setStatus(mapStreamStatus(nextStatus));
      },
      onEvent: (event) => {
        const payload = asNotificationPayload(event.data);
        const eventType = payload?.event_type || event.type;
        const targetId = typeof payload?.task_id === "string" && payload.task_id ? payload.task_id : null;

        if (eventType.startsWith("discovery_")) {
          void queryClient.invalidateQueries({ queryKey: queryKeys.discoveryRoot });
          if (targetId) {
            void queryClient.invalidateQueries({ queryKey: queryKeys.discovery(targetId) });
            if (eventType === "discovery_turn_started") {
              setThinkingSessions((prev) => {
                if (prev.has(targetId)) return prev;
                const next = new Set(prev);
                next.add(targetId);
                return next;
              });
            } else if (eventType === "discovery_turn_completed" || eventType === "discovery_turn_failed") {
              setThinkingSessions((prev) => {
                if (!prev.has(targetId)) return prev;
                const next = new Set(prev);
                next.delete(targetId);
                return next;
              });
            }
          }
        } else if (eventType.startsWith("task_") || eventType.startsWith("stage_")) {
          void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
          if (targetId) {
            void queryClient.invalidateQueries({ queryKey: queryKeys.task(targetId) });
            if (eventType === "task_completed" || eventType === "stage_completed") {
              void queryClient.invalidateQueries({ queryKey: queryKeys.diff(targetId) });
              void queryClient.invalidateQueries({ queryKey: queryKeys.artifacts(targetId) });
            }
          }
          if (
            eventType === "task_completed" ||
            eventType === "task_approved" ||
            eventType === "task_failed" ||
            eventType === "task_review_paused" ||
            eventType === "task_cancelled"
          ) {
            void queryClient.invalidateQueries({ queryKey: queryKeys.metricsRoot });
          }
          if (
            eventType === "task_completed" ||
            eventType === "task_approved" ||
            eventType === "task_cancelled"
          ) {
            void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
          }
        } else if (eventType.startsWith("backlog_")) {
          void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
          if (targetId) {
            void queryClient.invalidateQueries({ queryKey: queryKeys.backlogItem(targetId) });
          }
        }

        for (const listener of listenersRef.current) {
          listener(event);
        }
      },
    });

    stream.start();

    const resync = () => {
      stream.reconnectNow();
      void queryClient.invalidateQueries({ queryKey: queryKeys.tasksRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.discoveryRoot });
      void queryClient.invalidateQueries({ queryKey: queryKeys.backlogRoot });
    };

    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        resync();
      }
    };

    const onOnline = () => {
      resync();
    };

    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("online", onOnline);

    return () => {
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("online", onOnline);
      stream.close();
    };
  }, [queryClient]);

  return (
    <RealtimeStatusContext.Provider value={status}>
      <RealtimeSubscribeContext.Provider value={subscribe}>
        <RealtimeDiscoveryThinkingContext.Provider value={thinkingSessions}>
          {children}
        </RealtimeDiscoveryThinkingContext.Provider>
      </RealtimeSubscribeContext.Provider>
    </RealtimeStatusContext.Provider>
  );
}
