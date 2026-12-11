import type { ReactNode } from "react";
import type { SignalTone } from "@/domain/status";
import { labelForStatus, toneForStatus } from "@/domain/status";
import { cn } from "./cn";

const TONE_BG: Record<SignalTone, string> = {
  running: "bg-signal-running",
  attention: "bg-signal-attention",
  pass: "bg-signal-pass",
  fail: "bg-signal-fail",
  idle: "bg-signal-idle",
};

const TONE_TEXT: Record<SignalTone, string> = {
  running: "text-signal-running",
  attention: "text-signal-attention",
  pass: "text-signal-pass",
  fail: "text-signal-fail",
  idle: "text-signal-idle",
};

export function toneTextClass(tone: SignalTone): string {
  return TONE_TEXT[tone];
}

export function toneBgClass(tone: SignalTone): string {
  return TONE_BG[tone];
}

const GLYPH_DOTS: Record<Exclude<SignalTone, "running">, readonly (readonly [number, number])[]> = {
  pass: [
    [0, 3],
    [1, 4],
    [2, 3],
    [3, 2],
    [4, 1],
  ],
  fail: [
    [0, 0],
    [4, 0],
    [1, 1],
    [3, 1],
    [2, 2],
    [1, 3],
    [3, 3],
    [0, 4],
    [4, 4],
  ],
  attention: [
    [2, 0],
    [2, 1],
    [2, 2],
    [2, 4],
  ],
  idle: [
    [0, 2],
    [2, 2],
    [4, 2],
  ],
};

const RUNNING_CARDINAL_DOTS: readonly (readonly [number, number])[] = [
  [2, 0],
  [4, 2],
  [2, 4],
  [0, 2],
];

const CHASE_DELAY_CLASSES = [
  "kb-led-chase-0",
  "kb-led-chase-1",
  "kb-led-chase-2",
  "kb-led-chase-3",
] as const;

type SignalGlyphProps = {
  tone: SignalTone;
  /** Clockwise stepped LED chase, meaningful for live running work. */
  active?: boolean;
  className?: string;
};

/** 13px 5x5 dot-matrix semantic glyph. Decorative: always pair with text. */
export function SignalGlyph({ tone, active = false, className }: SignalGlyphProps) {
  return (
    <svg
      viewBox="0 0 15 15"
      fill="currentColor"
      aria-hidden="true"
      focusable="false"
      data-tone={tone}
      className={cn("size-glyph shrink-0", TONE_TEXT[tone], className)}
    >
      {tone === "running" ? (
        <>
          <circle cx={7.5} cy={7.5} r={1.1} className="opacity-35" />
          {RUNNING_CARDINAL_DOTS.map(([col, row], idx) => (
            <circle
              key={`${col}-${row}`}
              cx={1.5 + col * 3}
              cy={1.5 + row * 3}
              r={1.15}
              className={active ? cn("motion-safe:animate-led-chase", CHASE_DELAY_CLASSES[idx]) : undefined}
            />
          ))}
        </>
      ) : (
        GLYPH_DOTS[tone].map(([col, row]) => (
          <circle key={`${col}-${row}`} cx={1.5 + col * 3} cy={1.5 + row * 3} r={1.15} />
        ))
      )}
    </svg>
  );
}

/** 3-LED horizontal telemetry strip for SSE connection state. */
export function TelemetryGlyph({ live, className }: { live: boolean; className?: string }) {
  return (
    <svg
      viewBox="0 0 17 5"
      fill="currentColor"
      aria-hidden="true"
      focusable="false"
      className={cn("h-1.5 w-auto shrink-0", live ? "text-signal-running" : "text-signal-idle", className)}
    >
      {[0, 1, 2].map((idx) => (
        <circle
          key={idx}
          cx={2.5 + idx * 6}
          cy={2.5}
          r={1.6}
          className={!live ? cn("motion-safe:animate-led-chase", CHASE_DELAY_CLASSES[idx]) : undefined}
        />
      ))}
    </svg>
  );
}

type StatusLabelProps = {
  status: string;
  /** Override the visible text (e.g. "ADR pendiente"). */
  label?: string;
  className?: string;
};

/** Dot-matrix glyph + uppercase mono label in text-muted. Never a colored pill. */
export function StatusLabel({ status, label, className }: StatusLabelProps) {
  const tone = toneForStatus(status);
  return (
    <span
      data-status={status}
      className={cn(
        "inline-flex items-center gap-2 font-mono text-meta uppercase tracking-wide text-text-muted",
        className,
      )}
    >
      <SignalGlyph tone={tone} active={status === "RUNNING"} />
      <span>{label ?? labelForStatus(status)}</span>
    </span>
  );
}

/** Same visual language when the tone is known but not a task status. */
export function SignalLabel({
  tone,
  children,
  active,
  className,
}: {
  tone: SignalTone;
  children: ReactNode;
  active?: boolean;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-2 font-mono text-meta uppercase tracking-wide text-text-muted",
        className,
      )}
    >
      <SignalGlyph tone={tone} active={active} />
      <span>{children}</span>
    </span>
  );
}
