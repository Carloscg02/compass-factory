import type { VerificationEvidence } from "@/api/types";
import type { TaskStatus } from "@/domain/status";

export const KNOWN_SSE_EVENTS = [
  "stage_started",
  "stage_completed",
  "live_log",
  "discovery_turn_started",
  "discovery_turn_completed",
  "task_awaiting_approval",
  "task_completed",
  "task_approved",
  "task_failed",
  "task_review_paused",
  "task_cancelled",
  "task_paused_cooldown",
  "task_feedback",
  "task_created",
  "task_started",
  "task_decided",
  "task_event",
  "backlog_updated",
  "message",
] as const;

export type KnownSseEventName = (typeof KNOWN_SSE_EVENTS)[number];

export interface NotificationSsePayload {
  event_type: string;
  task_id: string;
  repo_path: string;
  title: string;
  status: TaskStatus | string;
  stage_id: string;
  total_cost_usd: number;
  message: string;
  created_at: string;
  pr_url?: string | null;
  decision_options?: string[];
  evidence?: VerificationEvidence | null;
}

export interface LiveLogEntry {
  seq: number;
  ts: string;
  task_id: string;
  stage_id: string;
  stream: string;
  text: string;
}

export interface RealtimeEvent<T = unknown> {
  type: string;
  id: string | null;
  data: T;
}
