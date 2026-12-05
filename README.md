# Cortex AI

Personal knowledge intelligence: ingest documents, notes, PDFs and code, index
them for keyword + semantic retrieval, and ask questions answered only from
your sources with exact citations.

## What is implemented

| Area | Capability |
|---|---|
| Foundation | FastAPI backend, Next.js console, Postgres + pgvector, Alembic |
| Ingestion | 10 input formats, PyMuPDF/python-docx/Tree-sitter extraction, OCR for scans, dedup, retries |
| Retrieval | Postgres full-text + pgvector + RRF/weighted fusion, reranking, filters, `<mark>` highlights |
| Answers | Grounded RAG with citation verification and an insufficient-evidence gate |
| Research | Multi-stage research runs, evidence explorer, Markdown/PDF/DOCX reports |
| Graph | 11 node kinds, 8 relation types, evidence per edge, provenance and merges |
| Memory | Five memory categories, versions, conflict review, retention |
| Sync | Folder and Git sources, incremental sync, tombstones, deletion propagation |
| Integrations | GitHub connections, repo indexing, scoped service tokens, external API |
| Operations | JSON logs, request/trace ids, `/metrics`, `/readyz`, worker heartbeat, backups |

## Quick start

```bash
cp .env.example .env      # set SECRET_KEY for anything but dev
make dev                  # database, cache, migrations, API and web
```

`make dev` runs `scripts/dev-up.sh`: it starts Postgres and Redis if they are
not running, applies migrations, waits for `/api/v1/healthz`, then serves the
API on `:8000` and the console on `:3000`. Run the steps by hand if you prefer:
`pip install -r backend/requirements.txt`, `alembic upgrade head`, then
`uvicorn app.main:app` and `npm run dev`.

The worker process (`python3 backend/scripts/worker.py`) executes background
jobs when `WORKER_EXTERNAL=true`; without it the API runs them in-process.

## Verification

```bash
make test          # backend suite + coverage gate (≥75%)
make lint          # ruff check/format + eslint
make typecheck     # tsc --noEmit
make build         # production Next.js build
make e2e           # Playwright: auth, navigation, upload, search, chat
```

`python3 backend/scripts/e2e_phase8.py`, `benchmark_phase8.py` and
`verify_deployment_phase8.py` remain for the Phase 8 acceptance scenarios, and
`loadtest/search.js` is the k6 load baseline (`k6 run loadtest/search.js`).

## Documentation

- [INSTALLATION.md](INSTALLATION.md) — prerequisites and first run
- [ARCHITECTURE.md](ARCHITECTURE.md) — layers, data flow, invariants
- [API_REFERENCE.md](API_REFERENCE.md) — REST surface
- [SECURITY.md](SECURITY.md) — auth, isolation, known advisories
- [DEPLOYMENT.md](DEPLOYMENT.md) — Docker Compose and operations
- [BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md) — dump, verify, restore
- [MACOS_SETUP.md](MACOS_SETUP.md) — Apple Silicon notes
- [TROUBLESHOOTING.md](TROUBLESHOOTING.md) — common failures
- [USER_GUIDE.md](USER_GUIDE.md) — console walkthrough
- [DEVELOPER_GUIDE.md](DEVELOPER_GUIDE.md) — layout, tests, migrations
- `audit/` — Phase 8 verification reports

## Status

Phase 8 verification lives in [`audit/PRODUCTION_READINESS.md`](audit/PRODUCTION_READINESS.md).
It records what was executed, what passed, and what is blocked, including the
environment limits (container startup on threaded cgroup hosts, macOS hardware)
and one dependency advisory awaiting an upstream Next.js release.
