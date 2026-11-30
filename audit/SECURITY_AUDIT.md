# Security Audit — Phase 8

Scope: authentication, authorization, application security, AI-specific risks,
transport and headers, secrets, dependencies, and deployment defaults. Only
findings that were checked in code or exercised by a test are listed as verified.

## Verified controls

| Control | Implementation | Evidence |
|---|---|---|
| Password hashing | Argon2 via `pwdlib` | `app/core/security.py`; auth tests |
| Token lifetime and signing | Short-lived JWT, `SECRET_KEY` | `app/core/security.py` |
| Production key validation | Startup refuses the dev default or a key under 32 chars when `APP_ENV=production` | `app/core/config.py:95`; `test_production_requires_a_strong_secret` |
| Refresh rotation | Refresh tokens hashed, rotated, reuse rejected | `app/core/session_tokens.py`; `test_refresh_rotation_rejects_reuse` |
| Logout revocation | Access and refresh tokens revoked server-side | `test_logout_revokes_access_and_refresh_tokens` |
| Login lockout | After `LOGIN_MAX_FAILURES` per account/IP | `test_login_lockout_after_repeated_failures` |
| Auth throttling | Rate limiter returns 429 with `Retry-After` | `test_auth_throttle_returns_retry_after` |
| Authorization | Space and source grants evaluated in SQL joins; service tokens scoped and space-allowlisted | `app/services/permissions.py`, `app/services/retrieval.py:173` |
| XSS in highlights | Snippet HTML-escaped before `<mark>` wrapping | `app/services/retrieval.py` highlight path; tested |
| Upload safety | 25 MB cap, empty-file refusal, secret filename exclusion, secret-content screen marking the document failed | `app/services/parser.py:89,98`, `app/services/ingestion.py:303` |
| Sync safety | Sensitive directories and dot-files skipped | `app/services/sync.py` `_sensitive` |
| Secrets in memory | Credential-like memory text refused | `app/services/memory.py:75` |
| SSRF | Git sync accepts `https` only; folder roots absolute, no `..` | `app/services/sync.py` |
| Prompt injection | Evidence is labelled data; a document cannot close the evidence block | `app/prompts/rag_answer_v1.md`; `test_untrusted_context_cannot_be_closed_by_a_document` |
| Citation integrity | Markers must resolve to a retrieved passage; no invented pages/lines | `app/services/citations.py`, `generation.py` |
| Refusal on thin evidence | Below `RAG_MIN_COVERAGE` the answer is refused | `app/services/generation.py` |
| Security headers | `nosniff`, `DENY`, `no-referrer`, HSTS when enabled | `app/core/middleware.py:16-18,71` |
| Session cookies | `HttpOnly`, `SameSite=Lax`, `Secure` on https | `app/api/auth/[action]/route.ts` |
| Third-party tokens | Encrypted at rest with a key derived from `SECRET_KEY` | `app/core/crypto.py`, GitHub connections |
| Audit trail | Every mutation recorded with actor, IP, entity | `record_audit`, `GET /api/v1/audit` |
| Password/secret logging | Request bodies not logged; tokens redacted | `app/core/logging_config.py` |

## Findings

### F-1 — PostCSS advisories via Next 15's bundled dependency (high / moderate)

`npm audit --omit=dev`: 2 vulnerabilities (1 high, 1 moderate), single path
`node_modules/next/node_modules/postcss@8.4.31`, four advisories
(GHSA-qx2v-qp2m-jg93, GHSA-6g55-p6wh-862q, GHSA-fxqj-rqcc-2cmp,
GHSA-r28c-9q8g-f849). **Not reachable at runtime**: no user-supplied CSS is
processed. Fix requires Next 16 (breaking). An `overrides` entry was tested and
npm refuses it against Next's own pin; it was reverted. Accepted, documented,
tracked.

### F-2 — Container start blocked on this host (environmental)

Docker cannot create container tasks (`cgroupv2 ... threaded mode`). Not a
security defect in the application; it prevented verifying container-level
isolation *here*. Images build and the deployment path was verified natively.

### F-3 — `pip-audit` not run

The tool is not installed in this image and installing new tooling was out of
scope. The CI `security` job runs it (`continue-on-error: true`), so a future CI
run will produce the dependency report for Python.

## Mixed-origin / self-hosted deployment notes

- `HSTS_ENABLED` must be false when serving over plain http on localhost.
- Compose publishes only the web port; the database port is not published and
  the API is reachable only through the web container.
- `ALLOW_REGISTRATION=false` closes public sign-up on a shared instance.
- `/metrics` exposes process metrics only; restrict it at the proxy.

## Not found

No SQL string building, no `dangerouslySetInnerHTML` on user text (one use, on
escaped highlight HTML), no secrets in the repository (`.env` ignored; CI runs
gitleaks), no debug endpoints left enabled, no permissive CORS (`allow_origins`
is explicit).
