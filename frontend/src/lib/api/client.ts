export class ApiClientError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiClientError";
    this.status = status;
    this.detail = detail;
  }
}

export function getApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  if (!configured) return "";
  return configured.replace(/\/+$/, "");
}

const CSRF_COOKIE_NAME = "datapilot_csrf";
const MUTATING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
let inMemoryCsrfToken: string | null = null;
let unauthorizedHandler: (() => void) | null = null;

export function setCsrfToken(token: string | null): void {
  inMemoryCsrfToken = token;
}

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export function getCookieValue(name: string): string | null {
  if (typeof document === "undefined") return null;
  const cookies = document.cookie ? document.cookie.split(";") : [];
  for (const rawCookie of cookies) {
    const idx = rawCookie.indexOf("=");
    if (idx === -1) continue;
    const key = rawCookie.slice(0, idx).trim();
    if (key === name) {
      return decodeURIComponent(rawCookie.slice(idx + 1).trim());
    }
  }
  return null;
}

function extractErrorMessage(payload: unknown, fallback: string): string {
  if (!payload || typeof payload !== "object") return fallback;
  const obj = payload as Record<string, unknown>;
  if (typeof obj.detail === "string" && obj.detail.trim()) {
    return obj.detail;
  }
  if (Array.isArray(obj.detail) && obj.detail.length > 0) {
    return obj.detail
      .map((item) => {
        if (item && typeof item === "object" && "msg" in item) {
          const rec = item as { loc?: unknown[]; msg?: string };
          const loc = Array.isArray(rec.loc) ? rec.loc.slice(1).join(".") : "";
          return loc ? `${loc}: ${rec.msg ?? "Invalid value"}` : String(rec.msg ?? "Invalid value");
        }
        return String(item);
      })
      .join("; ");
  }
  if (typeof obj.message === "string" && obj.message.trim()) {
    return obj.message;
  }
  return fallback;
}

export interface ApiFetchOptions {
  timeoutMs?: number;
}

const DEFAULT_TIMEOUT_MS = 120_000;

export async function apiFetch<T>(
  path: string,
  init?: RequestInit,
  options?: ApiFetchOptions
): Promise<T> {
  const url = `${getApiBaseUrl()}${path}`;
  const headers = new Headers(init?.headers);
  if (init?.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const method = (init?.method ?? "GET").toUpperCase();
  if (MUTATING_METHODS.has(method) && !headers.has("X-CSRF-Token")) {
    const csrfToken = getCookieValue(CSRF_COOKIE_NAME) ?? inMemoryCsrfToken;
    if (csrfToken) {
      headers.set("X-CSRF-Token", csrfToken);
    }
  }

  const timeoutMs = options?.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const controller = new AbortController();
  const callerSignal = init?.signal;
  const onCallerAbort = () => controller.abort(callerSignal?.reason);
  if (callerSignal) {
    if (callerSignal.aborted) {
      controller.abort(callerSignal.reason);
    } else {
      callerSignal.addEventListener("abort", onCallerAbort, { once: true });
    }
  }
  const timer =
    timeoutMs > 0 ? setTimeout(() => controller.abort("timeout"), timeoutMs) : null;

  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      headers,
      credentials: init?.credentials ?? "include",
      signal: controller.signal,
      cache: "no-store",
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      if (callerSignal?.aborted) {
        throw new ApiClientError(0, "Request was cancelled.");
      }
      throw new ApiClientError(
        408,
        "Request timed out. The backend may still be processing a long-running operation."
      );
    }
    throw new ApiClientError(
      0,
      "Unable to reach the DataPilot backend. Verify the FastAPI server is running."
    );
  } finally {
    if (timer !== null) clearTimeout(timer);
    if (callerSignal) callerSignal.removeEventListener("abort", onCallerAbort);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const contentType = response.headers.get("content-type") || "";
  let parsed: unknown = null;
  if (contentType.includes("application/json")) {
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
  } else {
    const text = await response.text();
    parsed = text ? { detail: text } : null;
  }

  if (!response.ok) {
    if (
      response.status === 401 &&
      unauthorizedHandler &&
      !path.startsWith("/api/auth/login") &&
      !path.startsWith("/api/auth/register") &&
      !path.startsWith("/api/auth/reset-password") &&
      !path.startsWith("/api/auth/me")
    ) {
      unauthorizedHandler();
    }
    const msg = extractErrorMessage(parsed, `Request failed with status ${response.status}`);
    throw new ApiClientError(response.status, msg);
  }

  return parsed as T;
}
