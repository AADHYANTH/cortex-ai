# Developer Guide

## Repository layout

```
app/                     Next.js console (App Router)
  (console)/             dashboard, documents, search, chat, graph,
                         research, memory, sync, github, settings
  api/backend/[...path]/ BFF proxy that adds the bearer token
  api/auth/[action]/     cookie-setting route handlers
components/              UI primitives and app shell
lib/                     API client, server fetch helpers, types
backend/
  app/api/routes/        FastAPI routers
  app/services/          domain logic (ingestion, retrieval, rag, research, …)
  app/core/              config, db, security, middleware, metrics, logging
  alembic/versions/      migrations 0001–0008
  tests/                 pytest suite (owns database cortex_test)
  scripts/               worker, benchmarks, deployment and e2e checks
  sdk/                   Python client for the external API
  evals/                 golden question set for retrieval evaluation
docs/, .mlai/            design notes and team conventions
```

## Setup

```bash
cp .env.example .env
cd backend && python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

The console needs `npm ci` and `npm run dev` in a second terminal. Without an
LLM endpoint the app runs in extractive mode; that is supported, not a bug.

## Tests

The suite creates and owns `cortex_test`; `tests/conftest.py` overwrites
`DATABASE_URL` so a shell variable can never point it at a real database, and
each fixture run truncates tables. PostgreSQL must be reachable at
`postgresql://postgres:postgres@localhost:5432`.

```bash
cd backend
python -m pytest tests -q                    # full suite
python -m pytest tests/test_hardening_phase8.py -q
```

Lint and format (CI runs both, plus `compileall`):

```bash
python -m ruff check app scripts tests sdk
python -m ruff format --check app scripts tests sdk
```

Frontend checks:

```bash
npx tsc --noEmit
npx eslint . --max-warnings=0
npm run build
```

Build into a separate directory if a dev server is running:
`NEXT_DIST_DIR=.next-check npx next build` then delete it.

## Verification scripts

| Script | Run | What it proves |
|---|---|---|
| `backend/scripts/e2e_phase8.py` | `python scripts/e2e_phase8.py` | End-to-end scenarios A–I against a live API: auth, ingestion, search, citations, graph, research, memory, sync, permissions. |
| `backend/scripts/benchmark_phase8.py` | `python scripts/benchmark_phase8.py` | Latency and throughput on a disposable database (`cortex_bench`). |
| `backend/scripts/verify_deployment_phase8.py` | `python scripts/verify_deployment_phase8.py` | Compose manifest, image builds, readiness, graceful shutdown, web build. |
| `backend/scripts/backup_restore_check.py` | `python scripts/backup_restore_check.py --source-url …` | A dump restores and matches row counts. |

Each script creates and drops its own database; none touches `cortex` or
`cortex_test`.

## Migrations

```bash
cd backend
alembic revision -m "what changed"   # then edit the file
alembic upgrade head
alembic downgrade -1                 # only for a migration you just wrote
```

Migrations are forward-only in production. Add a test that exercises the new
columns through the API rather than asserting on raw SQL.

## Adding a feature

1. Model and migration first; keep columns nullable or defaulted so a rolling
   deploy does not break the previous container.
2. Service function with unit tests, then a router that only validates input and
   maps errors.
3. Permission check in the query, not after it.
4. Audit entry for anything that mutates data.
5. Console screen + a Playwright-style browser check at 390 px and 1280 px.
6. Update `API_REFERENCE.md` and `audit/REQUIREMENTS_TRACEABILITY.md`.

## Conventions

- `ruff` is the formatter and linter; there is no Black config and no isort run.
- Errors use the shared shape `{"error": {"code", "message", "request_id"}}`.
- Every new endpoint returns ids as UUID strings and uses the pagination helper.
- Do not special-case test inputs in application code; if a test needs a branch,
  the branch belongs in the test.
- Never weaken, skip or delete a test to make a run green.

## Debugging a failing check

Read the first failing assertion, not the last line of output. For an API
failure, hit `/api/v1/readyz` before reading code — most 401/500 storms in this
project came from PostgreSQL being down. For a browser failure, open the page at
the failing viewport and check the console; a hydration warning naming a browser
extension id is not an application bug.
