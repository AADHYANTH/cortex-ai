# API Reference

Base path: `/api/v1`. All endpoints except health and authentication require a
bearer access token.

## Search

`POST /api/v1/search` accepts a query, a mode (`hybrid`, `vector`, `keyword`),
a fusion method (`rrf` or `weighted`), an optional rerank setting and filters
for document ids, space ids, source ids, MIME types, heading text, tags and a
creation date range. It returns ranked hits with snippets, highlights, score
breakdowns and retrieval timings.

## Chat

`POST /api/v1/chat` returns a complete answer with citations.
`POST /api/v1/chat/stream` returns server-sent events: `plan`, `sources`,
`token`, `replace`, `done` and `error`. The `done` event contains the validated
answer, its citations, the citation audit, token usage and a trace id.

## Upload

`POST /api/v1/documents` accepts multipart uploads. The maximum file size is
**25 MB**; larger files are rejected with HTTP 413. A duplicate file, detected
by its SHA-256 content hash, returns HTTP 409.

## Error format

Errors are JSON objects with `detail` and a stable error code. Authentication
failures return 401, missing resources 404, conflicts 409, oversized uploads
413 and validation problems 422.

## Health

`GET /api/v1/healthz` is a liveness probe. `GET /api/v1/readyz` checks the
database connection and the pgvector extension and returns both flags.

## Evaluation

`POST /api/v1/evals/run` evaluates retrieval against a supplied question set
and stores the run. `GET /api/v1/evals/runs` lists previous runs with metrics.
