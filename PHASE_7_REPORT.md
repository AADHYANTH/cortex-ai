# Cortex AI — Phase 7 Report: Ecosystem Integrations & Developer Intelligence

## What shipped

1. **GitHub integration** (`app/services/github.py`, `app/services/repo_index.py`, `app/api/routes/github.py`)
   - PAT and GitHub App credentials; tokens AES(Fernet)-encrypted at rest, only a SHA-256 fingerprint echoed back.
   - Retry (3 attempts, exponential backoff), 30 s timeouts, stable error categories (`github_auth`, `github_rate_limited`, `github_not_found`, `github_unreachable`, `github_server_error`).
   - Repo discovery on connect; per-repo approve/revoke gating indexing; branch selection.
   - Indexing runs through the Phase 6 sync pipeline (shallow clone → chunk → embed) and then extracts **real code symbols** — functions, classes, methods, imports with true line ranges — for Python (AST), JavaScript/TypeScript, Java and Go.

2. **External service API** (`/integration/v1/*`, `app/api/routes/external.py`)
   - Scoped service tokens (`ctx_<client>_…`, 10 scopes, per-space narrowing, per-minute rate limits, rotation, revocation, expiry).
   - Endpoints: `GET /health`, `POST /ask` (grounded RAG with citations), `POST /research/tasks` (async deep research), `GET /tasks`, `GET /tasks/{id}`, `POST /tasks/{id}/cancel`.
   - Every call: scope check → rate limit → structured log with request id, trace id, duration, error category, retrieval metrics.

3. **Async task engine** (`app/services/integration_tasks.py`, `app/services/task_runner.py`)
   - Idempotent creation via `idempotency_key` (unique per workspace); duplicates return the original task.
   - Progress tracking, cancellation (queued tasks cancel immediately; running tasks cooperatively).
   - Webhooks: HTTPS + public-IP allowlist (SSRF guard), HMAC-SHA256 signatures with timestamp (300 s replay window), 3 delivery attempts with backoff, delivery status recorded.

4. **SDKs**
   - Python: `backend/sdk/cortex_sdk.py` (`CortexClient`: ask, search, research tasks, wait_for_task, webhook verification).
   - TypeScript: `lib/cortex-client.ts` (same surface, typed, AbortSignal timeouts, `verifyWebhook`).

5. **Dashboard** — new GitHub page (`app/(console)/github/page.tsx`) with connect, approve/revoke, index, index status, symbol search API.

## Verification (this run)

| Check | Command | Result |
|---|---|---|
| Phase 7 suite | `python3 -m pytest tests/test_integrations_phase7.py -q` | **20 passed** |
| Full backend suite | `python3 -m pytest tests -q` | **136 passed** |
| Lint/format | `ruff check .` / `ruff format --check .` | All checks passed / 111 files already formatted |
| Frontend static | `tsc --noEmit && eslint . --max-warnings=0` | clean |
| Production build | `npm run build` | compiled, all routes emitted |
| Browser | login → GitHub page at 390 px and 1280 px | interactive, 0 errors, no overflow/clipping/contrast issues |

## Scenarios covered by tests (20)

Connection with encrypted credential & fingerprint · bad token rejected · token never stored plaintext · revoke hides connection · approve→index→symbols with real line numbers · index requires approval · symbol extraction (Python AST + TS regex) · token issuance returns raw once · unknown scope 422 · missing bearer 401 · health + scope enforcement + revoked token · rate limit 429 · rotation revokes old · request logs · grounded ask with citations · space-narrowed token isolation · research task idempotency · webhook signature roundtrip · webhook URL SSRF guard · task cancel · Python SDK shapes.
