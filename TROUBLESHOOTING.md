# Troubleshooting

Every entry below is a failure this project actually produced during development,
with the cause and the fix. Check `/api/v1/readyz` first: it names which
dependency is down.

## "Your session expired. Please sign in again."

This message means the API answered 401 for the stored token. Causes, in order of
likelihood:

1. **The environment was rebuilt** (`scripts/init_env.sh`, a new `.env`, a new
   `SECRET_KEY`). Every cookie signed with the old key is invalid, including the
   refresh token, so the browser must sign in once more.
2. **The access token aged out** — 12 h by default (`ACCESS_TOKEN_MINUTES`);
   the refresh token lasts 48 h and rotates on every use.
3. **A refresh race** — two parallel requests both tried to rotate the same
   refresh token; one won and the other was rejected. The client now retries a
   401 once (picking up the rotated cookie) and the proxy only clears the access
   cookie when there is no refresh token to rotate, so a healthy session is no
   longer dropped.

Signing in again is the fix for 1 and 2. If the message appears immediately
after a fresh sign-in, check that the API is reachable (`/api/v1/readyz`) and
that the web server was started from the same build as `.next` — a `next start`
process that outlives a rebuild serves manifests for chunks that no longer exist.

## The dashboard logs in but every page shows no data / everything returns 401

Cause: the API is up but cannot reach PostgreSQL, so authentication fails and
the BFF returns 401 for every call. This is also what breaks the pytest suite —
all 145 tests error at fixture setup with `connection refused` on port 5432.

```bash
curl -s localhost:8000/api/v1/readyz | jq
pg_isready -h localhost -p 5432
mlai-service start postgres     # or: sudo systemctl start postgresql
```

Do not change auth code for this; fix the database.

## `/readyz` returns 503 with `vector_extension`

The connected database has no `vector` extension. Run, as a superuser:

```sql
create extension if not exists vector;
create extension if not exists pg_trgm;
```

Or use the `pgvector/pgvector:pg16` image, which includes both.

## `/readyz` reports the worker heartbeat as stale

`WORKER_EXTERNAL=true` makes readiness require a live worker. Either start it
(`python scripts/worker.py`, or the `worker` service in Compose) or set
`WORKER_EXTERNAL=false` for a single-process setup. A worker that crashes on
start logs the reason before exiting; the most common cause is a missing
`DATABASE_URL` in its environment.

## Dev server: `__webpack_require__.n is not a function` after a rebuild

The development server served a webpack chunk from a build that no longer matched
its runtime, so React never hydrated and a form post bounced through
`/login?next=/`. This is a dev-server/HMR class of failure reported upstream
(Next.js discussion #46145); in this repository it appeared after `.next` was
rebuilt while the dev server kept running, and cleared by stopping the server,
`rm -rf .next` and starting it again. Production builds are unaffected.

When verifying UI, check the production build (`npx next build` then
`npx next start`): that is what ships.

## `next build` breaks the running dev server (ENOENT under `.next`)

`next dev` and `next build` write to the same `.next` directory; running a build
while the dev server is live corrupts its manifests. Stop the dev server first,
or build elsewhere:

```bash
NEXT_DIST_DIR=.next-check npx next build && rm -rf .next-check
```

If `.next` is already corrupted, stop the dev server, `rm -rf .next`, and start
it again. Never delete `.next` while `next dev` is running.

## `docker compose up` fails: "cannot enter cgroupv2 ... it is in threaded mode"

The host runs with the systemd cgroup driver in threaded mode while dockerd uses
`cgroupfs`. Images still build; container *start* fails. Fix on the host by
configuring the Docker daemon with `"exec-opts": ["native.cgroupdriver=systemd"]`
in `/etc/docker/daemon.json` and restarting Docker. On sandboxed CI hosts without
cgroup delegation this cannot be fixed; run the images on a normal host. The
project records this as an environment blocker, not an application bug.

## `docker compose up` says `POSTGRES_PASSWORD` is required

Compose uses `${POSTGRES_PASSWORD:?...}` on purpose so an empty password cannot
reach production. Set it in `.env` (copy `.env.example` first).

## Port already in use on 3000 / 8000

```bash
ss -ltnp | grep -E ':3000|:8000'
```

Stop the other process, or set `WEB_PORT` / run uvicorn with another `--port`.
The web container takes only `WEB_PORT`; the API is not published at all in
Compose.

## Upload returns 409 `duplicate_document`

The same bytes already exist in the workspace (SHA-256 match). The response
contains the existing document id; open it instead of uploading again, or delete
the old one first.

## Saving a memory returns 422 `sensitive_content`

A memory record containing what looks like a credential (token, private key,
password assignment) is refused rather than stored in plain text
(`app/services/memory.py:75`). Remove the secret from the text.

## Upload returns 422 or a document shows status `failed`

Two different rejection paths, both deliberate:

- **422 on upload** — the filename is on the secrets exclusion list (`.env` and
  its variants, key and certificate suffixes) or the file is over
  `MAX_UPLOAD_BYTES` (25 MB) or empty. See `filename_blocked()` in
  `app/services/parser.py:89`.
- **Document `failed` with `rejected: true`** — the text preview matched a
  secret pattern (API key, private key, password assignment). Nothing was
  stored; `GET /documents/{id}/audit` shows the reason as `document.rejected`.
  Removing the secret and re-uploading is the fix.

## Sync skips files you expected to see

Folder and repository sync deliberately skip sensitive paths: anything under a
sensitive directory name and any dot-file (`.env`, `.ssh`, `.npmrc`) — see
`_sensitive()` in `app/services/sync.py`. That is a safety rule, not a bug; keep
secrets out of the synced folder.

## Search returns nothing although documents are ready

- Documents must be attached to a space you can read; check the space selector.
- Restricted sources are excluded even for granted users unless explicitly
  requested; search a non-restricted space.
- In keyword-only mode, an empty `chunks.tsv` index means the migration did not
  run: `cd backend && alembic upgrade head`.

## Research run stays `queued`

Runs advance through the worker, like ingestion. A `queued` run with no worker
heartbeat means the worker is not running. A run in `running` that never moves
has a stuck job; restart the worker and it requeues expired leases.

## Answers say `mode: extractive` or `degraded_reason` is set

No LLM endpoint is configured or it is unreachable. Set `LLM_BASE_URL`,
`LLM_API_KEY` and `LLM_MODEL`, then check `GET /api/v1/settings/models`. This is
degraded but correct behaviour, not a failure.

## `npm audit` reports a postcss advisory in next's own dependencies

`node_modules/next/node_modules/postcss@8.4.31` (GHSA-fxqj-rqcc-2cmp). It is
pinned by Next 15; an npm `overrides` entry does not apply and breaks install
consistency. It resolves with Next 16. The exposure is limited to CSS generation
at build time. See `SECURITY.md` and `audit/SECURITY_AUDIT.md`.

## CI: `ruff check` fails on import order

```bash
cd backend && python -m ruff check app scripts tests sdk --fix
python -m ruff format app scripts tests sdk
```

## CI: `tsc --noEmit` reports errors in `.next/types` after a route was deleted

Generated types are stale. Remove `.next` (with the dev server stopped) and run
`npx tsc --noEmit` again.

## Logs and where to look

- API: JSON lines on stdout with `request_id`, `trace_id`, `status`, `duration_ms`.
- Worker: same format, `component=worker`, job id and retry count.
- Audit trail in the product: `GET /api/v1/audit` and per-document
  `GET /api/v1/documents/{id}/audit`.
