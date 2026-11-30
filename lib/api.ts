export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function parseError(res: Response): Promise<string> {
  try {
    const body = await res.json();
    const detail = body?.detail;
    if (typeof detail === "string") return detail;
    if (detail && typeof detail === "object") {
      if (typeof detail.message === "string") return detail.message;
      return JSON.stringify(detail);
    }
    if (typeof body?.message === "string") return body.message;
  } catch {
    /* non-JSON error body */
  }
  return `Request failed (${res.status})`;
}

function send(path: string, init?: RequestInit): Promise<Response> {
  const headers = new Headers(init?.headers);
  if (init?.body && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  return fetch(`/api/backend${path}`, {
    ...init,
    headers,
    cache: "no-store",
  });
}

const EXPIRED = "Your session expired. Please sign in again.";

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  let res = await send(path, init);
  if (res.status === 401) {
    // The proxy rotates the refresh token on 401; when several requests race,
    // only one rotation wins. Retrying once picks up the new cookie instead of
    // treating a healthy session as expired.
    res = await send(path, init);
    if (res.status === 401) {
      if (typeof window !== "undefined") {
        const next = window.location.pathname + window.location.search;
        window.location.href = `/login?next=${encodeURIComponent(next)}&error=${encodeURIComponent(EXPIRED)}`;
      }
      throw new ApiError(EXPIRED, 401);
    }
  }
  if (!res.ok) throw new ApiError(await parseError(res), res.status);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const apiGet = <T>(path: string) => api<T>(path);
export const apiPost = <T>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
export const apiDelete = (path: string) => api<void>(path, { method: "DELETE" });
