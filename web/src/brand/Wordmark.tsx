import type { SVGProps } from "react";

type WordmarkProps = Omit<SVGProps<SVGSVGElement>, "viewBox">;

const WORDMARK_LETTERS: readonly { offset: number; dots: readonly (readonly [number, number])[] }[] = [
  {
    offset: 0,
    dots: [
      [0, 0], [0, 1], [0, 2], [3, 2], [0, 3], [2, 3], [0, 4], [1, 4], [0, 5], [2, 5], [0, 6], [3, 6],
    ],
  },
  {
    offset: 48,
    dots: [
      [0, 0], [0, 1], [0, 2], [1, 2], [2, 2], [0, 3], [3, 3], [0, 4], [3, 4], [0, 5], [3, 5], [0, 6], [1, 6], [2, 6],
    ],
  },
  {
    offset: 96,
    dots: [
      [1, 2], [2, 2], [3, 3], [1, 4], [2, 4], [3, 4], [0, 5], [3, 5], [1, 6], [2, 6], [3, 6],
    ],
  },
  {
    offset: 144,
    dots: [
      [0, 2], [1, 2], [2, 2], [0, 3], [3, 3], [0, 4], [3, 4], [0, 5], [3, 5], [0, 6], [3, 6],
    ],
  },
  {
    offset: 192,
    dots: [
      [3, 0], [3, 1], [1, 2], [2, 2], [3, 2], [0, 3], [3, 3], [0, 4], [3, 4], [0, 5], [3, 5], [1, 6], [2, 6], [3, 6],
    ],
  },
];

/**
 * `kband` dot-matrix wordmark: pure vector 4x7 glyphs (62 circular LED dots)
 * on a 232x70 grid. Pure `currentColor`, crisp at any DPR and theme.
 */
export function Wordmark(props: WordmarkProps) {
  return (
    <svg
      viewBox="0 0 232 70"
      fill="currentColor"
      role="img"
      aria-label="kband"
      focusable="false"
      {...props}
    >
      {WORDMARK_LETTERS.map(({ offset, dots }) =>
        dots.map(([col, row]) => (
          <circle
            key={`${offset}-${col}-${row}`}
            cx={5 + offset + col * 10}
            cy={5 + row * 10}
            r={4.3}
          />
        )),
      )}
    </svg>
  );
}
