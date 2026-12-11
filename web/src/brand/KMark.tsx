import type { SVGProps } from "react";
import { cn } from "@/ui/cn";

/**
 * kband mark: LED dot-matrix capital K (11x12 grid, 80 circular dots).
 * Geometry lives on a 110x120 grid (pitch 10, dot radius 4.35 for deep ink
 * density against white surfaces). Pure `currentColor`.
 */
export const K_DOTS: readonly (readonly [number, number])[] = [
  [0, 0], [1, 0], [2, 0], [7, 0], [8, 0], [9, 0], [10, 0],
  [0, 1], [1, 1], [2, 1], [6, 1], [7, 1], [8, 1], [9, 1],
  [0, 2], [1, 2], [2, 2], [5, 2], [6, 2], [7, 2], [8, 2],
  [0, 3], [1, 3], [2, 3], [4, 3], [5, 3], [6, 3], [7, 3],
  [0, 4], [1, 4], [2, 4], [3, 4], [4, 4], [5, 4], [6, 4],
  [0, 5], [1, 5], [2, 5], [3, 5], [4, 5], [5, 5],
  [0, 6], [1, 6], [2, 6], [3, 6], [4, 6], [5, 6], [6, 6],
  [0, 7], [1, 7], [2, 7], [3, 7], [5, 7], [6, 7], [7, 7],
  [0, 8], [1, 8], [2, 8], [5, 8], [6, 8], [7, 8],
  [0, 9], [1, 9], [2, 9], [6, 9], [7, 9], [8, 9],
  [0, 10], [1, 10], [2, 10], [7, 10], [8, 10], [9, 10],
  [0, 11], [1, 11], [2, 11], [7, 11], [8, 11], [9, 11], [10, 11],
];

/**
 * Optical 6x7 (27-dot) LED K for tiny UI sizes (<= 24px), keeping each dot
 * crisp and solid black instead of blurring into gray on white.
 */
export const K_COMPACT_DOTS: readonly (readonly [number, number])[] = [
  [0, 0], [1, 0], [4, 0], [5, 0],
  [0, 1], [1, 1], [3, 1], [4, 1],
  [0, 2], [1, 2], [2, 2], [3, 2],
  [0, 3], [1, 3], [2, 3],
  [0, 4], [1, 4], [2, 4], [3, 4],
  [0, 5], [1, 5], [3, 5], [4, 5],
  [0, 6], [1, 6], [4, 6], [5, 6],
];

type MarkProps = Omit<SVGProps<SVGSVGElement>, "viewBox"> & {
  /** Accessible name; omit for decorative usage next to visible text. */
  title?: string;
  /** Subtle LED scan animation while waiting for auth/session bootstrap. */
  loading?: boolean;
  /** Optical 6x7 dot grid for compact chrome sizes (<= 24px). */
  compact?: boolean;
};

export function KMark({ title, loading = false, compact = false, className, ...props }: MarkProps) {
  const labelled = Boolean(title);
  const dots = compact ? K_COMPACT_DOTS : K_DOTS;
  return (
    <svg
      viewBox={compact ? "0 0 60 70" : "0 0 110 120"}
      fill="currentColor"
      role={labelled ? "img" : undefined}
      aria-label={labelled ? title : undefined}
      aria-hidden={labelled ? undefined : true}
      focusable="false"
      className={cn(loading && "motion-safe:animate-led-scan", className)}
      {...props}
    >
      {dots.map(([col, row]) => (
        <circle key={`${col}-${row}`} cx={5 + col * 10} cy={5 + row * 10} r={4.35} />
      ))}
    </svg>
  );
}
