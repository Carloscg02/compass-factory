import { useEffect, useState } from "react";
import { KNOWN_SSE_EVENTS, type LiveLogEntry, type RealtimeEvent } from "./events";
import { buildTaskStreamResumeUrl, EventStream, type EventStreamStatus } from "./eventStream";
import type { RealtimeStatus } from "./status";

const MAX_LOG_LINES = 500;
const MAX_TASK_EVENTS = 200;

function mapStreamStatus(status: EventStreamStatus): RealtimeStatus {
  if (status === "closed") return "idle";
  return status;
}

function extractLogLine(data: unknown): string | null {
  if (typeof data === "string") return data;
  if (data && typeof data === "object" && "text" in data) {
    const text = (data as Partial<LiveLogEntry>).text;
    return typeof text === "string" ? text : null;
  }
  return null;
}

export function useTaskStream(
  taskId: string,
  enabled: boolean,
): {
  lines: readonly string[];
  events: readonly RealtimeEvent[];
  status: RealtimeStatus;
} {
  const [lines, setLines] = useState<string[]>([]);
  const [events, setEvents] = useState<RealtimeEvent[]>([]);
  const [streamStatus, setStreamStatus] = useState<RealtimeStatus>("idle");

  useEffect(() => {
    if (!enabled || !taskId) {
      return;
    }

    const stream = new EventStream({
      url: `/api/tasks/${encodeURIComponent(taskId)}/stream`,
      buildResumeUrl: buildTaskStreamResumeUrl,
      eventNames: KNOWN_SSE_EVENTS,
      onStatusChange: (nextStatus) => {
        setStreamStatus(mapStreamStatus(nextStatus));
      },
      onEvent: (event) => {
        if (event.type === "live_log") {
          const line = extractLogLine(event.data);
          if (line !== null) {
            setLines((prev) => {
              const next = [...prev, line];
              return next.length > MAX_LOG_LINES ? next.slice(next.length - MAX_LOG_LINES) : next;
            });
          }
          return;
        }
        setEvents((prev) => {
          const next = [...prev, event];
          return next.length > MAX_TASK_EVENTS ? next.slice(next.length - MAX_TASK_EVENTS) : next;
        });
      },
    });

    stream.start();

    return () => {
      stream.close();
    };
  }, [taskId, enabled]);

  return {
    lines,
    events,
    status: enabled && taskId ? streamStatus : "idle",
  };
}
