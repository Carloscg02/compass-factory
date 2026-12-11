type ClassValue = string | false | null | undefined | 0;

/** Minimal class joiner (no runtime deps). */
export function cn(...values: ClassValue[]): string {
  return values.filter(Boolean).join(" ");
}
