import { cookies } from "next/headers";
import { redirect } from "next/navigation";

const API = process.env.API_INTERNAL_URL ?? "http://localhost:8000";

export class ServerApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export async function serverApi<T>(path: string, init?: RequestInit): Promise<T> {
  const jar = await cookies();
  const token = jar.get("cortex_token")?.value;
  const refresh = jar.get("cortex_refresh")?.value;

  async function call(accessToken?: string) {
    const headers = new Headers(init?.headers);
    if (init?.body && !(init.body instanceof FormData)) {
      headers.set("content-type", "application/json");
    }
    if (accessToken) headers.set("authorization", `Bearer ${accessToken}`);
    return fetch(`${API}/api/v1${path}`, {
      ...init,
      headers,
      cache: "no-store",
    });
  }

  let response = await call(token);
  if (response.status === 401 && refresh) {
    const renewed = await fetch(`${API}/api/v1/auth/refresh`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ refresh_token: refresh }),
      cache: "no-store",
    });
    if (renewed.ok) {
      const pair = (await renewed.json()) as { access_token: string };
      response = await call(pair.access_token);
    }
  }
  if (response.status === 401) redirect("/login");

  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const body = await response.json();
      if (typeof body?.detail === "string") message = body.detail;
      else if (typeof body?.detail?.message === "string") message = body.detail.message;
    } catch {
      /* keep generic message */
    }
    throw new ServerApiError(message, response.status);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}
