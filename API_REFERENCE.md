# API Reference

Base URL: `http://localhost:8000/api/v1`. OpenAPI JSON is served at
`/api/v1/openapi.json`, and the interactive docs at `/docs`.

## Conventions

- **Auth**: `Authorization: Bearer <access_token>` from `POST /auth/login`.
  Service tokens (`cortex_...`, created under `/integrations/tokens`) use the
  same header and are limited to the scopes granted to them.
- **Errors**: every failure returns
  `{"error": {"code": "...", "message": "...", "request_id": "..."}}`
  with an HTTP status that matches the code (`401 unauthorized`,
  `403 forbidden`, `404 not_found`, `409 conflict`, `422 validation_error`,
  `429 rate_limited`, `503 not_ready`).
- **Pagination**: list endpoints take `limit` (default 50, max 200) and
  `offset`; they return `{"items": [...], "total": n, "limit": ..., "offset": ...}`.
- **Ids**: all identifiers are UUID strings.

## Health and operations

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/healthz` | no | Liveness: process answers, no dependencies touched. |
| GET | `/readyz` | no | Readiness: database, pgvector, storage, Redis (when configured), worker heartbeat. Returns 503 with per-check detail when a dependency is down. |
| GET | `/metrics` | no* | Prometheus text format. Disable with `METRICS_ENABLED=false`. |
| GET | `/version` | no | Build info (`GIT_COMMIT`, `BUILD_TIME`). |
| GET | `/stats` | yes | Workspace counters for the dashboard. |
| GET | `/jobs` | yes | Background job list with state and retries. |
| GET | `/audit` | yes | Audit log of mutating actions. |

\* Restrict `/metrics` at the reverse proxy; it exposes process metrics only,
no ids or content.

## Auth

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/register` | Create an account (disabled when `ALLOW_REGISTRATION=false`). |
| POST | `/auth/login` | Exchange email/password for an access token. Locked after `LOGIN_MAX_FAILURES` failures. |
| POST | `/auth/refresh` | Rotate the refresh token. |
| POST | `/auth/logout` | Revoke the current refresh token. |
| GET | `/auth/me` | Current user. |

## Spaces, sources, workspace

| Method | Path | Purpose |
|---|---|---|
| GET/POST | `/spaces` | List / create spaces. |
| PATCH/DELETE | `/spaces/{space_id}` | Rename / delete a space. |
| POST | `/spaces/{space_id}/documents/{document_id}` | Attach a document to a space. |
| POST/DELETE | `/spaces/{space_id}/grants[/{user_id}]` | Grant / revoke space access. |
| GET/POST | `/workspace/members` | Workspace membership. |
| GET/POST | `/sources` | Registered sources. |
| PATCH | `/sources/{source_id}` | Update a source (sensitivity, permissions). |
| POST/DELETE | `/sources/{source_id}/grants[/{user_id}]` | Source-level grants. |
| GET/PUT | `/settings/models` | Active embedding/generation model configuration. |

## Documents

| Method | Path | Purpose |
|---|---|---|
| GET/POST | `/documents` | List (filter by space, status, source) / upload (multipart: `file`, `title`, optional `space_id`, `source_id`). |
| GET | `/documents/{document_id}` | Metadata, extraction status, hash. |
| GET | `/documents/{document_id}/chunks` | Chunk text with offsets. |
| GET | `/documents/{document_id}/versions` | Version history (Phase 6). |
| POST | `/documents/{document_id}/reindex` | Re-run ingestion. |
| DELETE | `/documents/{document_id}` | Delete document, chunks, embeddings, vectors, graph edges and cached answers. |
| GET | `/documents/{document_id}/export` | Original file download. |
| GET | `/documents/{document_id}/audit` | Ingestion events for one document. |

## Search and chat

| Method | Path | Purpose |
|---|---|---|
| POST | `/search` | Hybrid retrieval. Body: `{"query": "...", "space_ids": [], "source_ids": [], "mode": "hybrid\|keyword\|vector", "top_k": 8, "filters": {...}, "expand_query": false, "rerank": true}`. Returns `results` with `score`, `highlights` (`<mark>` around matched terms, HTML-escaped) and citation metadata. |
| POST | `/chat` | Grounded answer for the current user. Body: `{"question": "...", "space_ids": []}`. Returns `answer`, `citations[]`, `conversation_id`. |
| POST | `/chat/stream` | Same, as server-sent events (`token`, `citations`, `done`). |
| GET | `/conversations` | Conversation list. |
| GET | `/conversations/{id}/messages` | Message history with citations. |
| DELETE | `/conversations/{id}` | Delete a conversation. |

Access is filtered in SQL: results from spaces or sources the caller cannot read
are never returned. A private space needs a space grant; a restricted source
needs a source grant (the workspace owner holds both implicitly). Research runs
additionally default to workspace-visible sources only.

## Research

| Method | Path | Purpose |
|---|---|---|
| GET | `/research/templates` | Research templates. |
| GET/POST | `/research/projects` | Project list / create. |
| GET/PATCH/DELETE | `/research/projects/{project_id}` | Project detail and lifecycle. |
| POST | `/research/projects/{project_id}/runs` | Start a run (`depth`, selected spaces/sources). |
| GET | `/research/runs` | Run list with status. |
| GET | `/research/runs/{run_id}` | Run detail. |
| POST | `/research/runs/{run_id}/pause\|resume\|cancel` | Run control. |
| GET | `/research/runs/{run_id}/stages` | Stage progress. |
| GET | `/research/runs/{run_id}/events` | Event stream. |
| GET | `/research/runs/{run_id}/evidence` | Evidence explorer rows. |
| GET | `/research/runs/{run_id}/comparison` | Source comparison. |
| GET | `/research/runs/{run_id}/contradictions` | Contradiction list. |
| GET | `/research/runs/{run_id}/gaps` | Gap analysis. |
| GET | `/research/runs/{run_id}/report` | Final report with citations. |
| GET | `/research/runs/{run_id}/report/export` | Markdown export. |
| GET | `/research/runs/{run_id}/citations` | Citation table for the report. |

## Knowledge graph

| Method | Path | Purpose |
|---|---|---|
| GET | `/graph` | Nodes and edges (filters: `kind`, `relation`, `space_id`, `q`). |
| GET | `/graph/stats` | Counts per node kind and relation. |
| GET | `/graph/search` | Search nodes by name. |
| GET | `/graph/corrections` | Correction history. |
| GET | `/graph/entities/{entity_id}` | Entity detail with evidence per edge. |
| GET | `/graph/entities/{entity_id}/expand` | Neighbourhood expansion. |
| PATCH | `/graph/entities/{entity_id}` | Correct a label or kind. |
| POST | `/graph/entities/{entity_id}/merge` | Merge a duplicate into this entity. |
| POST | `/graph/entities/{entity_id}/approve-topic` | Approve a user topic node. |
| POST | `/graph/topics` | Create an approved topic. |
| GET/PATCH | `/graph/edges/{edge_id}` | Edge detail / correct relation. |
| DELETE | `/graph/edges/{edge_id}` | Reject an edge. |

## Memory

| Method | Path | Purpose |
|---|---|---|
| GET/POST | `/memories` | List / create a memory record. |
| GET | `/memories/search` | Semantic + lexical memory search. |
| GET | `/memories/stats` | Counts per memory category. |
| GET | `/memories/conflicts` | Pending conflicts. |
| POST | `/memories/conflicts/{conflict_id}/resolve\|dismiss` | Resolve a conflict. |
| GET | `/memories/activity` | Recent memory changes. |
| GET | `/memories/export` | Full export (JSON). |
| GET/PATCH/DELETE | `/memories/{memory_id}` | Detail, edit, delete. |
| GET | `/memories/{memory_id}/versions` | Version history. |
| GET/POST/DELETE | `/memory[/{memory_id}]` | Legacy simple memory entries used by the external API. |

## Sync

| Method | Path | Purpose |
|---|---|---|
| GET/POST | `/sync/sources` | Sync sources (folder/git/upload). |
| GET/DELETE | `/sync/sources/{source_id}` | Detail / delete. |
| GET | `/sync/sources/{source_id}/snapshots` | Snapshots taken per sync. |
| GET | `/sync/sources/{source_id}/items` | Items with change status. |
| GET | `/sync/jobs`, `/sync/jobs/{job_id}` | Sync job state. |
| POST | `/sync/jobs/{job_id}/cancel` | Cancel a sync job. |

## GitHub and integrations

| Method | Path | Purpose |
|---|---|---|
| POST/GET | `/github/connections` | Connect a repo host (token encrypted at rest) / list. |
| DELETE | `/github/connections/{connection_id}` | Remove a connection and its indexed code. |
| GET | `/github/connections/{connection_id}/repos` | Repos visible to the token. |
| POST | `/github/connections/{connection_id}/repos/{repo_id}/approve\|revoke` | Approve or revoke indexing. |
| GET | `/github/symbols` | Indexed symbols (files, line ranges). |
| GET | `/integrations/scopes` | Scopes a token can be granted. |
| POST/GET | `/integrations/tokens` | Create (secret shown once) / list service tokens. |
| POST | `/integrations/tokens/{token_id}/rotate` | Rotate a token. |
| DELETE | `/integrations/tokens/{token_id}` | Revoke. |
| GET | `/integrations/logs` | Gateway request log. |

## External API (`/api/v1/ext`)

Scoped, idempotent surface for other systems. All calls need a service token
with the matching scope; `Idempotency-Key` makes POSTs replay-safe.

| Method | Path | Scope |
|---|---|---|
| GET | `/ext/health` | `health` |
| POST | `/ext/ask` | `ask` |
| POST | `/ext/search` | `search` |
| POST | `/ext/research/tasks` | `research` |
| GET | `/ext/tasks/{task_id}`, `/ext/tasks` | `research` |
| POST | `/ext/tasks/{task_id}/cancel` | `research` |
| GET/POST | `/ext/memory/search`, `/ext/memory` | `memory` |
| POST | `/ext/code/context` | `code` |
| POST | `/ext/citations/lookup` | `search` |

## Evals

| Method | Path | Purpose |
|---|---|---|
| POST | `/evals/run` | Run the golden question set against the current pipeline. |
| GET | `/evals/runs`, `/evals/runs/{run_id}` | Run history and per-question results. |
