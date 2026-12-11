/** Level-1 lifecycle states persisted by the factory (core/models.py). */
export const TASK_STATUSES = [
  "QUEUED",
  "RUNNING",
  "PAUSED_COOLDOWN",
  "AWAITING_APPROVAL",
  "COMPLETED",
  "FAILED",
  "CANCELLED",
] as const;

export type TaskStatus = (typeof TASK_STATUSES)[number];

/** Semantic signal tones — the ONLY place color enters the UI. */
export type SignalTone = "running" | "attention" | "pass" | "fail" | "idle";

export const STATUS_TONE: Record<TaskStatus, SignalTone> = {
  QUEUED: "idle",
  RUNNING: "running",
  PAUSED_COOLDOWN: "idle",
  AWAITING_APPROVAL: "attention",
  COMPLETED: "pass",
  FAILED: "fail",
  CANCELLED: "idle",
};

export const STATUS_LABEL: Record<TaskStatus, string> = {
  QUEUED: "En cola",
  RUNNING: "En curso",
  PAUSED_COOLDOWN: "Enfriando",
  AWAITING_APPROVAL: "Requiere acción",
  COMPLETED: "Completada",
  FAILED: "Fallida",
  CANCELLED: "Cancelada",
};

export const TERMINAL_STATUSES: ReadonlySet<TaskStatus> = new Set([
  "COMPLETED",
  "FAILED",
  "CANCELLED",
]);

export function isTaskStatus(value: unknown): value is TaskStatus {
  return typeof value === "string" && (TASK_STATUSES as readonly string[]).includes(value);
}

export function toneForStatus(status: string): SignalTone {
  return isTaskStatus(status) ? STATUS_TONE[status] : "idle";
}

export function labelForStatus(status: string): string {
  return isTaskStatus(status) ? STATUS_LABEL[status] : status;
}
