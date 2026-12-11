export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly body?: unknown;

  constructor(status: number, detail: string, body?: unknown) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.body = body;
  }
}

function formatValidationDetail(items: unknown[]): string | null {
  const parts: string[] = [];
  for (const item of items) {
    if (!item || typeof item !== "object") continue;
    const record = item as { loc?: unknown; msg?: unknown };
    const msg = typeof record.msg === "string" ? record.msg : "";
    if (!msg) continue;
    const locParts = Array.isArray(record.loc)
      ? record.loc.filter((part) => typeof part === "string" || typeof part === "number").map(String)
      : [];
    const field = locParts.filter((part) => part !== "body").join(".");
    parts.push(field ? `${field}: ${msg}` : msg);
  }
  return parts.length > 0 ? parts.join("; ") : null;
}

function extractErrorDetail(body: unknown, status: number, statusText: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail)) {
      const formatted = formatValidationDetail(detail);
      if (formatted) return formatted;
    }
  }
  if (typeof body === "string" && body.trim()) {
    return body.trim();
  }
  return statusText ? `${status} ${statusText}` : `HTTP ${status}`;
}

async function parseResponseBody(response: Response): Promise<unknown> {
  if (response.status === 204 || response.status === 205) {
    return undefined;
  }
  const text = await response.text();
  if (!text.trim()) {
    return undefined;
  }
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json") || text.startsWith("{") || text.startsWith("[")) {
    try {
      return JSON.parse(text) as unknown;
    } catch {
      return text;
    }
  }
  return text;
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const headers = new Headers(init?.headers);
  if (typeof init?.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(`/api${normalizedPath}`, {
    ...init,
    credentials: "include",
    headers,
  });

  const body = await parseResponseBody(response);
  if (!response.ok) {
    throw new ApiError(response.status, extractErrorDetail(body, response.status, response.statusText), body);
  }

  return body as T;
}
