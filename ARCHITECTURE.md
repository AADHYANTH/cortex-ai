# Cortex AI — Architecture

Cortex AI is a self-hostable personal knowledge intelligence platform. It ingests
approved documents, notes and repositories, indexes them for keyword and semantic
retrieval, builds a source-grounded knowledge graph and a structured memory, and
answers questions strictly from retrieved evidence with location-level citations.

All phases 1–8 are implemented: foundation, ingestion, retrieval/RAG, knowledge
graph, research intelligence, memory and sync, ecosystem integrations, and
production hardening. This document describes what runs today.

## 1. System context

```
                    ┌──────────────────────────────┐
                    │        Next.js console        │
                    │ dashboard · documents ·       │
                    │ search · chat · graph ·       │
                    │ research · memory · sync ·    │
                    │ github · settings             │
                    └───────────────┬──────────────┘
                                    │ httpOnly cookie
                                    │ BFF proxy /api/backend/*
                    ┌───────────────▼──────────────┐
   SDK / external   │        FastAPI backend        │
   services ───────▶│ auth · permissions · search   │
   (service tokens) │ research · graph · memory ·   │
                    │ integrations · jobs · audit   │
                    └───┬───────────┬───────────┬───┘
                        │           │           │
              ┌─────────▼──┐  ┌─────▼─────┐  ┌──▼────────────┐
              │ PostgreSQL │  │  Redis    │  │ LLM / embedding│
              │ + pgvector │  │  cache,   │  │ gateway        │
              │ + FTS      │  │  limits   │  │ (optional)     │
              └────────────┘  └───────────┘  └────────────────┘
```

## 2. Components

### Frontend (repo root)

- Next.js App Router, TypeScript, Tailwind CSS, shadcn/ui-style primitives.
- The JWT lives in an httpOnly, SameSite=Lax, Secure (when served over TLS)
  cookie; the browser never reads it. Route handlers under `app/api/auth/[action]`
  set and clear it; a refresh token is stored alongside for rotation.
- A catch-all BFF route (`app/api/backend/[...path]/route.ts`) attaches the
  bearer token, forwards to FastAPI, and transparently retries once after a token
  refresh. The API is never exposed to browser CORS.
- Screens: dashboard, documents, search, chat, graph, research (projects and a
  live run view), memory, sync, GitHub, settings.

### API (`backend/app`)

- FastAPI + Pydantic v2, async SQLAlchemy 2 over asyncpg.
- `app/core`: config (validated `SECRET_KEY` in production), DB session, JWT and
  password hashing, middleware (security headers, request ids, timing), JSON
  logging, Prometheus metrics, rate limiting, heartbeat, field encryption for
  third-party tokens.
- `app/api/routes`: auth, documents, spaces, workspace, search, chat, graph,
  research, memory, memories, sync, github, integrations, external, evals, health.
- `app/services`: domain logic, all unit/integration tested directly —
  `ingestion`, `parser`, `chunking`, `embeddings`, `retrieval`, `rerank`,
  `generation`, `rag`, `citations`, `permissions`, `entities`, `graph`, `memory`,
  `sync`, `sync_runner`, `github`, `repo_index`, `integration_gateway`,
  `integration_tasks`, `task_runner`, `evaluation`, `security_audit`,
  `session_tokens`, and the `research/` package (engine, evidence, analysis,
  reports, export).

### Data layer

- PostgreSQL 16 with `vector`, `pg_trgm`, `citext`.
- HNSW index (`vector_cosine_ops`) on `chunks.embedding`; GIN index on the
  generated `chunks.tsv` (`to_tsvector('english', content)`).
- Alembic migrations `0001`–`0008`; tests and containers apply `upgrade head`.
- Permissions are evaluated in SQL joins, never in prompt text.

### Storage

Uploaded originals live under `STORAGE_DIR/<workspace_id>/<document_id><ext>`.
The database stores a hash and path, never bytes. Deleting a document removes
chunks, embeddings, graph edges, sync items, cached answers and the stored file.

### Worker

`backend/scripts/worker.py` is a separate process. It dispatches queued jobs
(ingestion, research runs, sync, repo indexing) with a configurable concurrency,
writes a heartbeat to Redis (or a file fallback), recovers jobs abandoned by a
crashed worker on startup, and shuts down gracefully on SIGTERM. `/readyz`
reports the heartbeat age when `WORKER_EXTERNAL=true`.

## 3. Request flows

### Ingestion

1. Validate filename, size, emptiness and sensitivity of the bytes.
2. SHA-256 the content; duplicates in the workspace are rejected with 409.
3. Screen raw text for secrets; rejected files are recorded as failed audit
   events and never stored.
4. Persist the original, extract text (PyMuPDF, python-docx, Tree-sitter for
   code, OCR fallback for scanned PDFs), with per-page/per-line metadata.
5. Chunk (heading-aware Markdown, page-scoped PDF, line-scoped code).
6. Embed in batches; insert chunks.
7. Create the document node, extract entities and typed relationships with
   per-edge evidence, merge duplicates, create or update memory records.
8. Mark the document `ready`, complete the job, write an audit entry. A failed
   parse is retried with backoff up to the configured limit.

### Search and answering

1. Authenticate, resolve workspace and grants.
2. Retrieve with FTS and pgvector, fuse (RRF or weighted), optional query
   expansion and lexical/LLM rerank, apply metadata filters — all inside the
   caller's permitted spaces and sources.
3. Highlight matched terms (HTML-escaped) with surrounding context.
4. Generate with strict JSON and citation validation, or answer extractively by
   quoting retrieved passages when no LLM is configured.
5. Persist messages with citations, then audit.

### Research run

A run advances through staged work (plan, gather, compare, verify, synthesize)
as a background job. Each stage writes findings and evidence rows as it goes;
pause, resume and cancel act on the job state. The report is assembled from
stored evidence, so every sentence keeps a citation back to a document chunk.

## 4. Key design decisions

| Decision | Reason |
| --- | --- |
| Evidence before generation | Answers without retrieved context are refused; citations are validated against real context windows. |
| Hybrid search with RRF | Identifiers need keyword search, paraphrases need vectors; RRF needs no score calibration. |
| Permissions in SQL | A leak cannot be caused by a prompt. Private spaces and restricted sources require an explicit grant. |
| Extractive fallback | The product runs with zero external LLM keys; degraded mode is explicit. |
| Jobs in Postgres, worker separate | Recovery after a crash is a database operation; the API stays responsive under long ingestion. |
| Configurable embedding dimension | Offline default 384; hosted models via `EMBEDDING_DIM` and a migration. |
| Idempotency keys on the external API | Retries from other systems cannot duplicate work. |

## 5. Deployment topology

Docker Compose runs `db` (pgvector image, no published port), `redis`
(internal), `api` (uvicorn, non-root, read-only root filesystem), `worker`
(same image, worker command) and `web` (Next.js standalone, the only published
port). A reverse proxy terminates TLS; the web container proxies
`/api/backend` over the internal network. A 2 vCPU / 4 GB host is sufficient for
personal use; benchmarks and their methodology are in `audit/PERFORMANCE_REPORT.md`.

## 6. Operational guarantees

- `/healthz` answers without touching dependencies; `/readyz` checks database,
  pgvector, storage, Redis and worker heartbeat and returns 503 with details.
- Every request carries a request id in logs and in error bodies.
- `scripts/backup.sh` writes a verified, checksummed custom dump with rotation;
  `scripts/restore.sh` refuses to overwrite a non-empty database without
  `--force`; `backend/scripts/backup_restore_check.py` proves a dump restores
  into a scratch database and matches row counts.
- Migrations run before the API serves traffic; the container exits non-zero if
  `alembic upgrade head` fails rather than serving on a stale schema.
