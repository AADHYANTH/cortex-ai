"use server";

import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";

import { cookieSecure } from "@/lib/cookie-flags";

const API = process.env.API_INTERNAL_URL ?? "http://localhost:8000";
const COOKIE = "cortex_token";
const REFRESH = "cortex_refresh";

type Tokens = { access_token: string; refresh_token: string };

async function establish(
  path: "login" | "register",
  payload: Record<string, string>,
): Promise<Tokens | { error: string }> {
  try {
    const response = await fetch(`${API}/api/v1/auth/${path}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload),
      cache: "no-store",
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = data?.detail;
      return {
        error:
          typeof detail === "string"
            ? detail
            : path === "login"
              ? "Incorrect email or password"
              : "Could not create the account",
      };
    }
    return data as Tokens;
  } catch {
    return { error: "The Cortex API is unreachable. Start the backend on port 8000." };
  }
}

export async function authenticate(formData: FormData) {
  const mode = formData.get("mode") === "register" ? "register" : "login";
  const email = String(formData.get("email") ?? "").trim();
  const password = String(formData.get("password") ?? "");
  const name = String(formData.get("display_name") ?? "").trim();
  const next = String(formData.get("next") ?? "/");

  if (!email || !password) {
    redirect(`/login?mode=${mode}&error=${encodeURIComponent("Email and password are required")}`);
  }
  if (password.length < 8) {
    redirect(
      `/login?mode=${mode}&error=${encodeURIComponent("Password must be at least 8 characters")}`,
    );
  }

  const result = await establish(
    mode,
    mode === "register" ? { email, password, display_name: name } : { email, password },
  );
  if ("error" in result) {
    redirect(`/login?mode=${mode}&error=${encodeURIComponent(result.error)}`);
  }

  const jar = await cookies();
  const maxAge = 60 * 60 * 12;
  const secure = cookieSecure(await headers());
  jar.set(COOKIE, result.access_token, {
    httpOnly: true,
    sameSite: "lax",
    secure,
    path: "/",
    maxAge,
  });
  jar.set(REFRESH, result.refresh_token, {
    httpOnly: true,
    sameSite: "lax",
    secure,
    path: "/",
    maxAge: maxAge * 4,
  });
  redirect(next.startsWith("/") ? next : "/");
}

export async function signOut() {
  const jar = await cookies();
  jar.delete(COOKIE);
  jar.delete(REFRESH);
  redirect("/login");
}
