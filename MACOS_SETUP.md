# macOS Setup

> **Verification status: BLOCKED.** This project was developed and verified on
> Linux (Ubuntu, x86_64). No Apple hardware was available, so nothing in this
> document has been executed on macOS or on Apple silicon (M-series). Treat it as
> a recipe derived from the project's requirements and from upstream
> documentation, not as a tested procedure. The full limitations are recorded in
> `audit/MACOS_COMPATIBILITY.md`.

## Requirements

- macOS 13 or newer (Apple silicon or Intel).
- Docker Desktop for Mac 4.x with at least 4 GB of memory allocated.
- Optional, for running without containers: Python 3.12, Node.js 20+, PostgreSQL
  16 with the pgvector extension (`brew install postgresql@16 pgvector`).

## Option A — Docker Compose (recommended)

```bash
git clone <your-fork> cortex && cd cortex
cp .env.example .env
# set SECRET_KEY (python3 -c "import secrets; print(secrets.token_urlsafe(48))")
# set POSTGRES_PASSWORD, APP_ENV=production
docker compose config -q
docker compose build
docker compose up -d
open http://localhost:3000
```

Notes for Apple silicon:

- All images used are multi-arch (`postgres:16` via `pgvector/pgvector:pg16`,
  `redis:7-alpine`, `python:3.12-slim`, `node:22-alpine`); Docker Desktop pulls
  arm64 variants. The Python image compiles nothing from source, so no Rosetta
  is required.
- Give Docker Desktop at least 4 GB; the default 2 GB is tight for `api` +
  `worker` + `web` + `db` together.
- Keep the project inside your home directory. Docker Desktop only shares some
  paths by default; a directory outside the shared list makes bind mounts (for
  example `./backups`) appear empty.

## Option B — native, without containers

```bash
brew install postgresql@16 pgvector node python@3.12
brew services start postgresql@16
createdb cortex
psql cortex -c "create extension if not exists vector; create extension if not exists pg_trgm;"

cd backend
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example ../.env   # set DATABASE_URL=postgresql+asyncpg://...@localhost:5432/cortex
alembic upgrade head
uvicorn app.main:app --port 8000 &

cd ..
npm ci
npm run dev
```

The worker is a second terminal: `cd backend && python scripts/worker.py`.

## Known macOS-specific risks (untested)

- `scripts/backup.sh` and `restore.sh` rely on GNU-style `pg_dump`/`pg_restore`
  flags that Homebrew's PostgreSQL provides; they should work, but macOS's BSD
  `date` differs from GNU `date` — the scripts use `date -u +...`, which is
  portable.
- PyMuPDF and python-docx install as wheels on arm64; no build tools needed.
- The OCR path needs `tesseract` (`brew install tesseract`) if enabled.
- File watching (`next dev`) can hit the default `kern.maxfiles` limit on large
  repositories; raise it with `ulimit -n 10240` if the dev server warns.

## What to check on a Mac first

1. `docker compose up -d` and `docker compose ps` — every service `healthy`.
2. `curl -fsS localhost:8000/api/v1/readyz` — all checks `ok`.
3. Log in, upload a PDF, run a hybrid search and a chat question with a citation.
4. `cd backend && python -m pytest tests -q`.
5. `cd backend && python scripts/backup_restore_check.py --source-url ...`.

Report any deviation; until then macOS support is **unverified**, not supported.
