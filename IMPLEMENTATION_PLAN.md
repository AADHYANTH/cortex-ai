# Cortex AI — Implementation Plan

Eight phases. Each phase follows the same loop: inspect existing code, implement
the stated requirements, run real tests, fix confirmed defects, document results,
list remaining limitations, then stop.

Phase 1 is complete and verified. Phases 2–8 are planned, not implemented.

## Phase 1 — Foundation (done)

**Goal:** a real, deployable base with ingestion, hybrid retrieval, cited answers
and a working dashboard.

Delivered:
- Monorepo (`backend/`, Next app at the repo root), Docker Compose, GitHub Actions CI.
- PostgreSQL schema with pgvector + generated `tsvector`, HNSW and GIN indexes,
  Alembic migration `0001_initial`.
- Email/password auth (scrypt + JWT access/refresh), per-user workspace, tenant
  scoping in every query, audit log on auth and content mutations.
- Document ingestion: `.md`, `.txt`, `.pdf`, `.docx`, code and data files.
- Secret exclusion by filename and content scan; duplicate detection; rejection
  recorded without storing content.
- Chunking: heading-aware Markdown, page-scoped PDF, line-scoped code.
- Embeddings: deterministic offline hash embedder (384-d) and any
  OpenAI-compatible embeddings endpoint.
- Hybrid search (pgvector cosine + Postgres FTS, RRF fusion) with filters.
- Chat: evidence-first answers, strict citation validation, extractive fallback.
- Knowledge graph from deterministic entity extraction and co-occurrence edges,
  with entity evidence drill-down.
- Memory items with explicit create/list/delete.
- Delete, reindex and JSON export with provenance.
- Dashboard: login/register, overview, documents, search, chat with citation
  panel, graph canvas, memory, settings/audit; research placeholder.
- Tests: 15 backend tests covering auth, isolation, ingestion paths, search,
  citations, secret rejection, duplicates, graph, memory, deletion, health.

Known limitations (by design for this phase):
- Ingestion is synchronous inside the request; large PDFs block that request.
- The local embedder is lexical, so semantic quality is limited until a hosted
  embedding model is configured.
- Entity vocabulary is curated; code symbols are extracted by regex, not AST.
- No rate limiting, no SSRF surface yet (no remote fetching).
- Single-owner workspaces; no sharing or roles.
- PDFs without a text layer (scans) are rejected rather than OCR'd.

## Phase 2 — Retrieval quality and evaluation

- Hosted embedding provider presets (`text-embedding-3-small`, BGE, Voyage) with
  dimension-migration tooling.
- Query analysis: identifier detection, synonym expansion, HyDE (optional).
- Chunk-size and RRF tuning; cross-encoder reranker behind a feature flag.
- Golden question/answer set per workspace, offline recall@k and citation
  precision evaluation, regression gate in CI.
- Observability: Langfuse traces for retrieval and generation with prompt
  version, latency and token accounting.
- Tests: evaluation harness, reranker contract tests, migration test for a second
  embedding dimension.

## Phase 3 — Research workspace

- Research sessions: select sources, ask a structured question, produce a report
  with per-claim citations and a methodology section.
- Multi-document comparison tables; agreement/conflict detection with explicit
  "source facts vs inference" labelling.
- Report export (Markdown/PDF) with numbered references and provenance.
- Async report jobs on the worker queue with progress events.
- Human review step before a report is stored as a memory item.

## Phase 4 — Background jobs and synchronization

- Redis + worker (arq or RQ), idempotent jobs keyed by document hash.
- Streaming progress (SSE) for ingestion and reindex.
- Scheduled source sync: local folders, then GitHub repositories.
- Change detection: additions, modifications, deletions, renames.
- Retry/backoff, dead-letter queue, job metrics.

## Phase 5 — Codebase intelligence

- GitHub App/OAuth with repo selection, branch pinning and `.cortexignore`.
- Tree-sitter parsing for Python/TypeScript/Go/Rust: symbols, imports, call edges.
- Structural chunks with file/line provenance; symbol search.
- Cross-repository comparison ("compare my FastAPI auth implementations") with
  side-by-side citations to real files and line ranges.
- Incremental re-index on push webhooks.

## Phase 6 — Memory and personalization

- Memory extraction candidates with user approval (never silent writes).
- Scoped memory (global, project, time-limited), edit and expiry controls.
- Memory-aware retrieval with provenance back to the originating conversation.
- Prompt-injection and memory-poisoning defenses; memory audit trail.

## Phase 7 — Integrations and secure gateway

- API keys and OAuth client credentials for Jarvis OS and DevForge AI.
- Scoped endpoints: search, ask, document fetch, graph query; per-key rate limits
  and quotas; request signing and audit.
- Webhooks for ingestion events; OpenAPI-generated clients.
- Optional connectors (Notion, Google Drive) through an approved-connector flow.

## Phase 8 — Hardening and operations

- Backups/restore drills, migration rollback tests, retention policies.
- Load tests (retrieval p95, ingestion throughput) and capacity guidance.
- Security review: dependency and secret scanning in CI, CSP, CSRF review,
  penetration-test checklist, threat-model update.
- Deployment runbooks, upgrade guide, disaster recovery documentation.

## Verification discipline

Every phase ends with: commands run, real pass/fail output, defects found and
fixed, limitations listed. No phase is marked complete because code exists.
