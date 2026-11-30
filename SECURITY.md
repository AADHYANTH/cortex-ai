# Security

## Authentication

- Passwords hashed with Argon2 (`pwdlib`), never logged.
- Access tokens are short-lived JWTs signed with `SECRET_KEY`; `APP_ENV=production`
  refuses the development default or a key under 32 characters.
- Refresh tokens are stored hashed in `session_tokens`, rotated on use, and
  revoked on logout. Revocation is checked on every refresh.
- Login lockout after `LOGIN_MAX_FAILURES` failures per account/IP for
  `LOGIN_LOCKOUT_MINUTES`; auth endpoints are additionally rate limited.
- Cookies set by the Next.js route handlers are `HttpOnly`, `SameSite=Lax`, and
  `Secure` whenever the request scheme is https.

## Authorization

Every query is scoped by `workspace_id` and, for documents, by space access:

- Spaces can be private to the owner or shared with explicit grants.
- Retrieval applies space, source and document filters in SQL, not in Python.
- Research runs, memories, sync sources and graph entities carry the same
  workspace scoping.
- Service tokens carry explicit scopes (`ask:read`, `search:read`,
  `research:write`, …) and optionally a space allowlist. A token asking for a
  space outside its allowlist is refused (403), never silently widened.

## Application security

| Risk | Control |
|---|---|
| SQL injection | SQLAlchemy expressions only; no string-built SQL |
| XSS | Search snippets are HTML-escaped before `<mark>` wrapping; Markdown renders through react-markdown; no raw user HTML |
| CSRF | Session cookies are `SameSite=Lax`; mutating calls go through same-origin route handlers |
| SSRF | Git sync accepts `https` URLs only; folder roots must be absolute and free of `..` segments |
| Path traversal | Storage names are generated server-side; uploads keep only the base filename |
| Unsafe uploads | 25 MB cap, extension/mime validation, sensitive-file rules (`.env`, keys, credentials are rejected) |
| Malicious documents | Parsing happens out of process-safe libraries; extraction failures mark the document failed without crashing the API |
| Prompt injection | Retrieved text is inserted as labelled evidence and never as instructions; answers are gated on retrieval coverage |
| Secrets | All from environment; `.env` git-ignored; logs never include tokens or document bodies |

## AI security

Retrieved passages, repository files and tool output are treated as data:

1. The prompt template separates `SYSTEM` rules from `EVIDENCE` blocks.
2. Answers must cite retrieved chunks; the handler drops citations that do not
   resolve to a retrieved chunk.
3. If retrieval coverage falls below `RAG_MIN_COVERAGE`, the answer is refused
   as insufficient instead of being generated from model memory.
4. There is no tool-calling path where document text can trigger an action.

## Headers

`ObservabilityMiddleware` sets `X-Content-Type-Options: nosniff`,
`X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and
`Strict-Transport-Security` when `HSTS_ENABLED=true`.

## Dependency advisory

`npm audit --omit=dev` reports **2 vulnerabilities (1 high, 1 moderate)**, all
from one path: Next.js 15 bundles `postcss@8.4.31`, which is affected by four
PostCSS advisories (GHSA-qx2v-qp2m-jg93, GHSA-6g55-p6wh-862q,
GHSA-fxqj-rqcc-2cmp, GHSA-r28c-9q8g-f849 — XSS in stringified CSS and
arbitrary `.map` reads via `sourceMappingURL`). Cortex processes no user-supplied
CSS and runs no PostCSS on untrusted input, so none is reachable at runtime; the
fix ships with Next.js 16, a breaking upgrade that was not applied without a
migration request. An npm `overrides` entry was tried and does not apply (npm
rejects the version against Next's own pin), so it was reverted rather than left
in a broken state. Tracked in `audit/REMAINING_ISSUES.md`.

## Reporting

Security issues: open a private advisory in the repository rather than a public
issue. Include reproduction steps and the affected endpoint.
