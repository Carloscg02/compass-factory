import { useEffect, useState } from "react";
import { KNOWN_SSE_EVENTS, type LiveLogEntry, type RealtimeEvent } from "./events";
import { buildTaskStreamResumeUrl, EventStream, type EventStreamStatus } from "./eventStream";
import type { RealtimeStatus } from "./status";

const MAX_LOG_LINES = 500;
const MAX_TASK_EVENTS = 200;
const EMPTY_LINES: readonly string[] = [];
const EMPTY_EVENTS: readonly RealtimeEvent[] = [];

interface TaskStreamBuffer {
  taskId: string;
  lines: string[];
  events: RealtimeEvent[];
}

interface TaskStreamStatusState {
  taskId: string;
  status: RealtimeStatus;
}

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
  const [buffer, setBuffer] = useState<TaskStreamBuffer>(() => ({
    taskId,
    lines: [],
    events: [],
  }));
  const [streamStatus, setStreamStatus] = useState<TaskStreamStatusState>(() => ({
    taskId,
    status: "idle",
  }));

  useEffect(() => {
    if (!enabled || !taskId) {
      return;
    }

    const stream = new EventStream({
      url: `/api/tasks/${encodeURIComponent(taskId)}/stream`,
      buildResumeUrl: buildTaskStreamResumeUrl,
      eventNames: KNOWN_SSE_EVENTS,
      onStatusChange: (nextStatus) => {
        setStreamStatus({ taskId, status: mapStreamStatus(nextStatus) });
      },
      onEvent: (event) => {
        if (event.type === "live_log") {
          const line = extractLogLine(event.data);
          if (line !== null) {
            setBuffer((prev) => {
              const baseLines = prev.taskId === taskId ? prev.lines : [];
              const baseEvents = prev.taskId === taskId ? prev.events : [];
              const next = [...baseLines, line];
              return {
                taskId,
                lines: next.length > MAX_LOG_LINES ? next.slice(next.length - MAX_LOG_LINES) : next,
                events: baseEvents,
              };
            });
          }
          return;
        }
        setBuffer((prev) => {
          const baseLines = prev.taskId === taskId ? prev.lines : [];
          const baseEvents = prev.taskId === taskId ? prev.events : [];
          const next = [...baseEvents, event];
          return {
            taskId,
            lines: baseLines,
            events: next.length > MAX_TASK_EVENTS ? next.slice(next.length - MAX_TASK_EVENTS) : next,
          };
        });
      },
    });

    stream.start();

    return () => {
      stream.close();
    };
  }, [taskId, enabled]);

  const active = Boolean(enabled && taskId);
  return {
    lines: active && buffer.taskId === taskId ? buffer.lines : EMPTY_LINES,
    events: active && buffer.taskId === taskId ? buffer.events : EMPTY_EVENTS,
    status: active && streamStatus.taskId === taskId ? streamStatus.status : "idle",
  };
}
