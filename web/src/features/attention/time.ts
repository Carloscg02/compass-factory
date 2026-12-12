import { useEffect, useState } from "react";

function pad2(n: number): string {
  return String(Math.max(0, Math.floor(n))).padStart(2, "0");
}

/** Reactive clock updated on a timer (pure during render). */
export function useNowMs(intervalMs: number): number {
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return nowMs;
}

/** Elapsed clock for live tasks: "02:05" under 1h, "1h 04m" above. */
export function formatElapsed(isoDate: string, nowMs: number): string {
  const start = Date.parse(isoDate);
  if (!Number.isFinite(start)) return "00:00";
  const sec = Math.max(0, Math.floor((nowMs - start) / 1000));
  const hours = Math.floor(sec / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  const remSec = sec % 60;
  if (hours > 0) return `${hours}h ${pad2(mins)}m`;
  return `${pad2(mins)}:${pad2(remSec)}`;
}

/** Compact relative timestamp in Spanish for task rows. */
export function formatRelativeTime(isoDate: string, nowMs: number): string {
  const ts = Date.parse(isoDate);
  if (!Number.isFinite(ts)) return "—";
  const diffSec = Math.max(0, Math.floor((nowMs - ts) / 1000));
  if (diffSec < 60) return "ahora";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `hace ${mins} min`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `hace ${hours} h`;
  const days = Math.floor(hours / 24);
  if (days === 1) return "ayer";
  return `hace ${days} d`;
}

export function formatCostUsd(cost: number): string {
  if (!Number.isFinite(cost) || cost <= 0) return "$0.00";
  return cost < 0.01 ? `$${cost.toFixed(4)}` : `$${cost.toFixed(3)}`;
}

export function formatTokensCompact(total: number): string {
  if (!Number.isFinite(total) || total <= 0) return "0 tok";
  if (total >= 1000) return `${(total / 1000).toFixed(1)}k tok`;
  return `${Math.round(total)} tok`;
}

/** Compact duration in seconds, minutes, or hours for stage/task summaries. */
export function formatDurationSec(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "0s";
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const totalSec = Math.round(seconds);
  if (totalSec >= 3600) {
    const hours = Math.floor(totalSec / 3600);
    const mins = Math.floor((totalSec % 3600) / 60);
    return `${hours}h ${pad2(mins)}m`;
  }
  const mins = Math.floor(totalSec / 60);
  const rem = totalSec % 60;
  return `${mins}m ${pad2(rem)}s`;
}
