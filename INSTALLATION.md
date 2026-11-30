# Installation

## Prerequisites

| Component | Version | Notes |
|---|---|---|
| Python | 3.12+ | 3.14 is what CI and the reference host use |
| PostgreSQL | 16+ | must provide the `vector` extension (pgvector) |
| Node.js | 22+ | Next.js 15 console |
| Redis | 7+ | optional: rate limiting and worker heartbeat |

Optional: a local LLM endpoint (any OpenAI-compatible `/v1` server) for
generative answers. Without it the system answers extractively from retrieved
passages, still with citations.

## 1. Configuration

```bash
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # paste into SECRET_KEY
```

`APP_ENV=production` refuses to start with the development secret or a key
shorter than 32 characters.

Key settings (all optional except `DATABASE_URL` and `SECRET_KEY`):

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://postgres:postgres@localhost:5432/cortex` | async DSN |
| `STORAGE_DIR` | `storage` | uploaded files and heartbeat file |
| `MAX_UPLOAD_BYTES` | `26214400` | 25 MB upload cap |
| `EMBEDDING_PROVIDER` | `local` | `local` hash embeddings or `openai`-compatible |
| `LLM_BASE_URL` / `LLM_MODEL` | empty | leave empty for extractive answers |
| `WORKER_EXTERNAL` | `false` | `true` when a separate worker runs jobs |
| `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | console origins |

## 2. Database

```bash
createdb cortex
psql -d cortex -c 'CREATE EXTENSION IF NOT EXISTS vector'
cd backend && python3 -m alembic upgrade head
```

`alembic upgrade head` must reach `0008_hardening_phase8`.

## 3. Backend

```bash
python3 -m pip install -r backend/requirements.txt
cd backend && python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- `GET /api/v1/healthz` → `{"status":"ok"}`
- `GET /api/v1/readyz` → database, pgvector, storage and (when required) worker status
- `GET /docs` → OpenAPI explorer

## 4. Worker

```bash
cd backend && python3 scripts/worker.py
```

Set `WORKER_EXTERNAL=true` for the API when the worker runs separately; the
readiness probe then requires a heartbeat newer than `WORKER_HEARTBEAT_SECONDS`.

## 5. Console

```bash
npm install
npm run dev        # development, http://localhost:3000
npm run build && npm start   # production build
```

`API_INTERNAL_URL` must point at the backend; the browser only talks to the
Next.js app, which proxies `/api/*` through its route handler.

## 6. Verify the installation

```bash
cd backend && python3 -m pytest tests -q            # 145 tests
python3 scripts/verify_deployment_phase8.py         # manifest, readiness, shutdown, web build
```

## Uninstall

Stop the API, worker and web processes, then drop the database and the storage
directory. No system-wide files are written.
