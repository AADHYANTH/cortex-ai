import { NextResponse, type NextRequest } from "next/server";

const PUBLIC = ["/login"];
const isDev = process.env.NODE_ENV !== "production";

/** Content-Security-Policy with a per-request nonce, which Next applies to its own scripts. */
function contentSecurityPolicy(nonce: string): string {
  return [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${isDev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    `connect-src 'self'${isDev ? " ws: wss:" : ""}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

function withCsp(request: NextRequest, response: NextResponse): NextResponse {
  const nonce = Buffer.from(crypto.randomUUID()).toString("base64");
  response.headers.set("Content-Security-Policy", contentSecurityPolicy(nonce));
  return response;
}

export function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;
  if (
    pathname.startsWith("/_next") ||
    pathname.startsWith("/api") ||
    pathname.startsWith("/favicon") ||
    PUBLIC.includes(pathname)
  ) {
    return withCsp(request, NextResponse.next());
  }
  const token = request.cookies.get("cortex_token") ?? request.cookies.get("cortex_refresh");
  if (!token) {
    const url = request.nextUrl.clone();
    url.pathname = "/login";
    url.searchParams.set("next", pathname);
    return withCsp(request, NextResponse.redirect(url));
  }
  return withCsp(request, NextResponse.next());
}

export const config = {
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico).*)"],
};
