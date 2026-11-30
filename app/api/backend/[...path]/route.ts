import { NextResponse } from "next/server";

import { cookieSecure } from "@/lib/cookie-flags";

const API = process.env.API_INTERNAL_URL ?? "http://localhost:8000";
const COOKIE = "cortex_token";
const REFRESH = "cortex_refresh";

type Params = { params: Promise<{ path: string[] }> };

async function forward(req: Request, path: string[], token?: string) {
  const url = new URL(req.url);
  const target = `${API}/api/v1/${path.join("/")}${url.search}`;
  const headers = new Headers();
  const contentType = req.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);
  headers.set("accept", req.headers.get("accept") ?? "application/json");
  if (token) headers.set("authorization", `Bearer ${token}`);

  const hasBody = !["GET", "HEAD"].includes(req.method);
  const response = await fetch(target, {
    method: req.method,
    headers,
    body: hasBody ? await req.arrayBuffer() : undefined,
    cache: "no-store",
    redirect: "manual",
  });
  const responseType = response.headers.get("content-type") ?? "application/json";
  if (responseType.includes("text/event-stream")) {
    return {
      out: new NextResponse(response.body, {
        status: response.status,
        headers: {
          "content-type": "text/event-stream",
          "cache-control": "no-store, no-transform",
          connection: "keep-alive",
          "x-accel-buffering": "no",
        },
      }),
      response,
    };
  }
  const body = await response.arrayBuffer();
  const out = new NextResponse(body, {
    status: response.status,
    headers: {
      "content-type": responseType,
      "cache-control": "no-store",
    },
  });
  return { out, response };
}

async function refreshTokens(refresh: string) {
  const res = await fetch(`${API}/api/v1/auth/refresh`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ refresh_token: refresh }),
    cache: "no-store",
  });
  if (!res.ok) return null;
  return (await res.json()) as { access_token: string; refresh_token: string };
}

async function handler(req: Request, { params }: Params) {
  const { path } = await params;
  const cookieHeader = req.headers.get("cookie") ?? "";
  const cookies = new Map(
    cookieHeader
      .split(";")
      .map((part) => part.trim().split("="))
      .filter((pair) => pair.length === 2)
      .map(([k, v]) => [k, decodeURIComponent(v)]),
  );
  const token = cookies.get(COOKIE);
  const refresh = cookies.get(REFRESH);

  try {
    if (!token && !refresh) {
      return NextResponse.json({ detail: "Not authenticated" }, { status: 401 });
    }
    let result = await forward(req, path, token);
    if (result.response.status === 401 && refresh) {
      const pair = await refreshTokens(refresh);
      if (pair) {
        result = await forward(req, path, pair.access_token);
        const refined = result.out;
        const maxAge = 60 * 60 * 12;
        const secure = cookieSecure(req.headers);
        refined.cookies.set(COOKIE, pair.access_token, {
          httpOnly: true,
          sameSite: "lax",
          secure,
          path: "/",
          maxAge,
        });
        refined.cookies.set(REFRESH, pair.refresh_token, {
          httpOnly: true,
          sameSite: "lax",
          secure,
          path: "/",
          maxAge: maxAge * 4,
        });
        return refined;
      }
    }
    if (result.response.status === 401 && !refresh) {
      // Nothing to rotate; drop the dead access cookie so the middleware sends
      // the browser to /login instead of replaying an unusable token.
      result.out.cookies.delete(COOKIE);
    }
    return result.out;
  } catch (error) {
    console.error("backend proxy error", error);
    return NextResponse.json(
      { detail: "The Cortex API is unreachable. Check that the backend is running." },
      { status: 502 },
    );
  }
}

export { handler as GET, handler as POST, handler as PUT, handler as PATCH, handler as DELETE };
