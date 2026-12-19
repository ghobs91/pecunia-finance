/**
 * Typed API client.
 *
 * - credentials: include (session cookie)
 * - CSRF: reads the `pecunia_csrf` cookie and echoes it as `X-CSRF-Token`
 *   on all unsafe methods (double-submit protection).
 * - 401 → redirect to /login.
 */

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown) {
    super(typeof detail === "string" ? detail : `Request failed (${status})`);
    this.status = status;
    this.detail = detail;
  }
}

function readCookie(name: string): string | null {
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (UNSAFE.has(method)) {
    const csrf = readCookie("pecunia_csrf");
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }
  const resp = await fetch(`/api${path}`, {
    method,
    headers,
    credentials: "include",
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (resp.status === 401 && !path.startsWith("/auth/")) {
    window.location.href = "/login";
    throw new ApiError(401, "Not authenticated");
  }
  if (!resp.ok) {
    let detail: unknown = resp.statusText;
    try {
      const data = await resp.json();
      detail = data.detail ?? data;
    } catch {
      /* not JSON */
    }
    throw new ApiError(resp.status, detail);
  }
  if (resp.status === 204) return undefined as T;
  return (await resp.json()) as T;
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, body),
  del: <T>(path: string) => request<T>("DELETE", path),
};

/**
 * POST that reads NDJSON events as the server produces them.
 *
 * Used where a route reports progress instead of one final body (the AI
 * categorizer, which answers a batch at a time). Resolves once the stream
 * ends; an aborted `signal` rejects with the browser's AbortError.
 */
export async function postNdjson<T>(
  path: string,
  body: unknown,
  onEvent: (event: T) => void,
  signal?: AbortSignal,
): Promise<void> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const csrf = readCookie("pecunia_csrf");
  if (csrf) headers["X-CSRF-Token"] = csrf;
  const resp = await fetch(`/api${path}`, {
    method: "POST",
    headers,
    credentials: "include",
    body: JSON.stringify(body),
    signal,
  });
  if (resp.status === 401 && !path.startsWith("/auth/")) {
    window.location.href = "/login";
    throw new ApiError(401, "Not authenticated");
  }
  if (!resp.ok || !resp.body) {
    let detail: unknown = resp.statusText;
    try {
      const data = await resp.json();
      detail = data.detail ?? data;
    } catch {
      /* not JSON */
    }
    throw new ApiError(resp.status, detail);
  }
  const reader = resp.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += value;
    let newline = buffer.indexOf("\n");
    while (newline !== -1) {
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (line) onEvent(JSON.parse(line) as T);
      newline = buffer.indexOf("\n");
    }
  }
  const tail = buffer.trim();
  if (tail) onEvent(JSON.parse(tail) as T);
}

/** Multipart upload for CSV files. */export async function uploadCsv(file: File): Promise<CsvParseResponse> {
  const form = new FormData();
  form.append("file", file);
  const resp = await fetch("/api/imports/parse", {
    method: "POST",
    credentials: "include",
    body: form,
  });
  if (!resp.ok) {
    let detail: unknown = resp.statusText;
    try {
      detail = (await resp.json()).detail ?? detail;
    } catch {
      /* noop */
    }
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as CsvParseResponse;
}

export interface StatementCheck {
  label: string;
  printed: string;
  parsed: string;
  ok: boolean;
}

export interface StatementSummary {
  bank: string | null;
  account_last4: string | null;
  period_start: string | null;
  period_end: string | null;
  pages: number;
  row_count: number;
  total_charges: string;
  total_payments: string;
  checks: StatementCheck[];
  warnings: string[];
}

export interface CsvParseResponse {
  file_name: string;
  format?: "csv" | "statement";
  headers: string[];
  delimiter: string;
  total_rows: number;
  rows: Record<string, string>[];
  /** CSV only: the server kept the file; commit with this instead of rows. */
  session_token?: string | null;
  /** CSV only: rows beyond the first 500 exist and were not previewed. */
  truncated?: boolean;
  guessed_mapping: Record<string, string | null>;
  statement?: StatementSummary;
}
