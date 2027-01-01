export interface PrLink {
  href: string;
  label: string;
}

const PULL_PATH_RE = /\/pull\/(\d+)(?:\/|$)/;

/**
 * Parse a PR URL with strict scheme allow-listing. Returns null for unsafe or
 * malformed URLs so callers never render `javascript:`/`data:` links.
 */
export function parsePrLink(rawUrl: string | null | undefined): PrLink | null {
  if (!rawUrl) return null;
  const trimmed = rawUrl.trim();
  if (!trimmed) return null;
  let url: URL;
  try {
    url = new URL(trimmed);
  } catch {
    return null;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return null;
  const match = PULL_PATH_RE.exec(url.pathname);
  return {
    href: url.toString(),
    label: match ? `PR #${match[1]}` : "Ver PR",
  };
}
