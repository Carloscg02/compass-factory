import { createContext, useContext } from "react";

/** Live connection state of the global SSE stream (provided in T5). */
export type RealtimeStatus = "idle" | "connecting" | "live" | "reconnecting";

export const RealtimeStatusContext = createContext<RealtimeStatus>("idle");

export function useRealtimeStatus(): RealtimeStatus {
  return useContext(RealtimeStatusContext);
}
