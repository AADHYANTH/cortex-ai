# Security Review — 2026-11-27 (full codebase sweep)

Scope: backend (FastAPI), frontend (Next.js), dependencies, secrets posture.
Method: Bandit, pip-audit, npm audit, tracked-file secret scan, plus manual review
of auth, authorization (IDOR), cookies/CSRF, injection, SSRF, uploads, sync
connectors, headers and markdown rendering. All checks below were run on the
final code in this task.

## Findings fixed (each with a regression test in `backend/tests/test_security_hardening.py`)

| # | Severity | Finding | Fix |
|---|----------|---------|-----|
| 1 | Medium | Folder sync connector (`app/services/sync.py`) accepted any absolute server path as `root`, letting a workspace user ingest arbitrary server-readable files (source, config, secrets) — information disclosure across trust boundary. | Folder roots are now confined to the storage dir, the system temp dir, or roots explicitly allow-listed via `SYNC_FOLDER_ROOTS` (`app/core/config.py`). Regression: `test_folder_sync_rejects_roots_outside_allowlist`. |
| 2 | Low | JSON export (`app/api/routes/documents.py`) built `Content-Disposition` from the user-controlled document title without escaping — header injection/breakage via quotes, CR/LF or semicolons. | Filename now keeps only `[A-Za-z0-9-_.]`, truncates to 60 chars, falls back to `document.json`. Regression: `test_export_filename_never_injects_headers`. |
| 3 | Low | No `X-Content-Type-Options`, `X-Frame-Options` or `Referrer-Policy` on API responses. | Set globally in the response middleware (`app/main.py`). Regression: `test_security_headers_on_api_responses`. |
| 4 | Low (defense in depth) | `GitConnector._clone` accepted `http://` URLs even though the route blocks them; a future caller could downgrade transport. | Connector itself now requires `https://` only. Covered by route-level validation; connector check is fail-closed. |

## Findings assessed, no code change required

| Severity | Item | Assessment |
|----------|------|-----------|
| Informational | `python-jose` PYSEC-2026-4298 (HS256/DER key confusion) | Not exploitable: the only decode site pins `algorithms=["HS256"]` with a symmetric secret (`app/core/security.py:74`). No fix version yet; tracked here. |
| Resolved | PostCSS GHSA-qx2v-qp2m-jg93 (npm audit) | Was transitive inside Next.js 15 (`postcss@8.4.31`). Closed by an `overrides` entry pinning `postcss@^8.5.33` (resolved 8.5.34); `npm audit --omit=dev` now reports 0 vulnerabilities, and the production build was re-verified. |
| Informational | Bandit B105 hardcoded dev secret (`app/core/config.py:7`) | Dev-only default; production requires `SECRET_KEY` (validator rejects the dev value in prod mode). `.env` is git-ignored; no real secrets in tracked files. |
| Informational | Bandit B101 asserts in tests/scripts | Standard pytest usage, not shipped code paths. |

## Verified clean

- AuthN/AuthZ: bearer JWTs with rotation + revocation (`app/services/session_tokens.py`), login throttling with lockout + audit trail (`app/api/routes/auth.py`), every object fetch workspace-scoped (sampled all `session.get` call sites; the two bare fetches in `external.py` check token↔workspace ownership and 403/404).
- Cookies: `HttpOnly`, `SameSite=Lax`, `Secure` derived from `x-forwarded-proto` (`lib/cookie-flags.ts`); the backend API is token-based, so cookie-authenticated CSRF writes do not exist there; Next Server Actions are CSRF-protected by the framework's origin check.
- Injection: all database access via SQLAlchemy parameterised queries/ORM; no shell-built commands (the one `subprocess.run` in `app/services/sync.py` uses fixed argv, no shell, 600 s timeout).
- SSRF: outbound calls limited to git clone (https-only), api.github.com and the internal model/config endpoints; no user-supplied URL fetching elsewhere.
- Uploads: stored under a document UUID with a derived extension (no path traversal), size-limited, content secret-scanned with a sensitive-filename blocklist (`app/services/parser.py:89`).
- XSS: no `dangerouslySetInnerHTML`; untrusted document text is stored/served as JSON data, never as `text/html` (regression: `test_uploaded_document_content_is_not_rendered_as_html`).
- Secrets: tracked files scanned for high-entropy assignments and private keys — none; `.env` ignored; production secret validation enforced in `app/core/config.py`.

## Checks on final code

- `pytest tests -q`: **149 passed** (31.96 s), includes 4 new security regressions.
- `ruff check` + `ruff format --check`: clean, 107 files.
- `npx tsc --noEmit` + `npx eslint . --max-warnings=0`: clean.
