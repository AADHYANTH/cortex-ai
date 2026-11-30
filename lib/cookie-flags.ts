const HTTPS = "https";

export function cookieSecure(headersList: Headers): boolean {
  const explicit = process.env.COOKIE_SECURE;
  if (explicit === "true") return true;
  if (explicit === "false") return false;
  const forwarded = headersList.get("x-forwarded-proto")?.split(",")[0]?.trim();
  if (forwarded) return forwarded === HTTPS;
  const origin = headersList.get("origin");
  if (origin) return origin.startsWith(`${HTTPS}:`);
  return false;
}
