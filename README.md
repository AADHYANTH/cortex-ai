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
cp .env.example .env                       # set SECRET_KEY for anything but dev
python3 -m pip install -r backend/requirements.txt
createdb cortex && psql -d cortex -c 'CREATE EXTENSION IF NOT EXISTS vector'
cd backend && python3 -m alembic upgrade head
python3 -m uvicorn app.main:app --port 8000 # API docs at /docs

cd .. && npm install && npm run dev        # console at http://localhost:3000
```

The worker process (`python3 backend/scripts/worker.py`) executes background
jobs when `WORKER_EXTERNAL=true`; without it the API runs them in-process.

## Verification

```bash
cd backend && python3 -m pytest tests -q          # 145 tests, isolated cortex_test
python3 -m ruff check app scripts tests sdk
python3 scripts/e2e_phase8.py                     # scenarios A–I, 46 checks
python3 scripts/benchmark_phase8.py               # performance table
python3 scripts/verify_deployment_phase8.py       # scenario J
cd .. && npx tsc --noEmit && npx eslint . --max-warnings=0 && npm run build
```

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
