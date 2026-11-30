import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { cookieSecure } from "@/lib/cookie-flags";

const API = process.env.API_INTERNAL_URL ?? "http://localhost:8000";
const COOKIE = "cortex_token";
const REFRESH = "cortex_refresh";

type Tokens = { access_token: string; refresh_token: string };

function attach(res: NextResponse, tokens: Tokens, secure: boolean) {
  const maxAge = 60 * 60 * 12;
  res.cookies.set(COOKIE, tokens.access_token, {
    httpOnly: true,
    sameSite: "lax",
    secure,
    path: "/",
    maxAge,
  });
  res.cookies.set(REFRESH, tokens.refresh_token, {
    httpOnly: true,
    sameSite: "lax",
    secure,
    path: "/",
    maxAge: maxAge * 4,
  });
  return res;
}

async function handle(request: Request, path: string, body: unknown) {
  try {
    const response = await fetch(`${API}/api/v1/auth/${path}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      return NextResponse.json(
        { detail: data?.detail ?? "Authentication failed" },
        { status: response.status },
      );
    }
    return attach(NextResponse.json({ ok: true }), data as Tokens, cookieSecure(request.headers));
  } catch {
    return NextResponse.json(
      { detail: "The Cortex API is unreachable. Check that the backend is running." },
      { status: 502 },
    );
  }
}

async function readBody(request: Request) {
  try {
    return await request.json();
  } catch {
    return {};
  }
}

export async function POST(request: Request, { params }: { params: Promise<{ action: string }> }) {
  const { action } = await params;
  if (action === "login" || action === "register") {
    return handle(request, action, await readBody(request));
  }
  if (action === "logout") {
    const jar = await cookies();
    const access = jar.get(COOKIE)?.value;
    const refresh = jar.get(REFRESH)?.value;
    if (access) {
      await fetch(`${API}/api/v1/auth/logout`, {
        method: "POST",
        headers: { "content-type": "application/json", authorization: `Bearer ${access}` },
        body: JSON.stringify({ refresh_token: refresh ?? null }),
        cache: "no-store",
      }).catch(() => undefined);
    }
    const res = NextResponse.json({ ok: true });
    res.cookies.delete(COOKIE);
    res.cookies.delete(REFRESH);
    return res;
  }
  return NextResponse.json({ detail: "Unknown action" }, { status: 404 });
}
