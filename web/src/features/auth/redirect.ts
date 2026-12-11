export function sanitizeNextPath(raw: string | null | undefined): string {
  if (!raw) return "/";
  const trimmed = raw.trim();
  if (!trimmed.startsWith("/")) return "/";
  if (trimmed.startsWith("//") || trimmed.startsWith("/\\")) return "/";
  if (trimmed === "/login" || trimmed.startsWith("/login?") || trimmed.startsWith("/login/")) {
    return "/";
  }
  return trimmed;
}

export function buildLoginPath(pathname: string, search = ""): string {
  const target = sanitizeNextPath(`${pathname}${search}`);
  return `/login?next=${encodeURIComponent(target)}`;
}
