import type { BacklogItemKind, BacklogItemStatus, BacklogPriority } from "@/api/types";
import type { SignalTone } from "@/domain/status";

export function backlogTone(
  status: BacklogItemStatus | string,
  taskStatus?: string | null,
): SignalTone {
  if (status === "QUEUED" && taskStatus) {
    if (taskStatus === "FAILED") return "fail";
    if (taskStatus === "AWAITING_APPROVAL") return "attention";
    if (taskStatus === "COMPLETED") return "pass";
    if (taskStatus === "RUNNING") return "running";
  }
  switch (status) {
    case "IN_DISCOVERY":
    case "QUEUED":
      return "running";
    case "DONE":
      return "pass";
    case "OPEN":
    case "ARCHIVED":
    default:
      return "idle";
  }
}

export function backlogStatusLabel(status: BacklogItemStatus | string): string {
  switch (status) {
    case "OPEN":
      return "Abierta";
    case "IN_DISCOVERY":
      return "En Discovery";
    case "QUEUED":
      return "En cola";
    case "DONE":
      return "Hecha";
    case "ARCHIVED":
      return "Archivada";
    default:
      return status;
  }
}

export function backlogKindLabel(kind: BacklogItemKind | string): string {
  return kind === "phase" ? "Fase" : "Spec";
}

export function priorityClass(priority: BacklogPriority | string): string {
  switch (priority) {
    case "P0":
      return "text-signal-fail font-semibold";
    case "P1":
      return "text-signal-attention font-semibold";
    case "P2":
      return "text-text-secondary";
    case "P3":
    default:
      return "text-text-muted";
  }
}
