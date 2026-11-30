# Cortex AI — API Contracts

Base URL: `/api/v1`. OpenAPI: `/api/docs`, schema: `/api/openapi.json`.
All request/response bodies are JSON except document upload and export.

## Authentication

`Authorization: Bearer <access_token>` on every endpoint except `/healthz`,
`/readyz` and `/auth/register|login|refresh`. Errors: `401` missing/invalid
token, `403` disabled account or registration off.

### POST /auth/register

```json
{"email": "ada@example.com", "password": "min-8-chars", "display_name": "Ada"}
```

`201` → `{access_token, refresh_token, token_type}`. `409` email exists,
`403` registration disabled, `422` validation.

### POST /auth/login

Same body without `display_name`; `200` token pair, `401` wrong credentials.

### POST /auth/refresh

`{"refresh_token": "..."}` → new pair. `401` if expired/wrong type.

### GET /auth/me

```json
{"id":"uuid","email":"ada@example.com","display_name":"Ada",
 "workspace_id":"uuid","workspace_name":"Ada's workspace"}
```

## Documents

### POST /documents

`multipart/form-data`: `file` (required), `title` (optional), `source_id`
(optional). Returns `201` `Document`:

```json
{"id":"uuid","title":"design","original_filename":"design.md",
 "mime_type":"text/markdown","byte_size":640,"page_count":0,
 "status":"ready","error":null,
 "metadata":{"parser_kind":"markdown","chunk_count":6,
             "embedding_model":"local-hash","embedding_dim":384,
             "indexed_at":"2026-02-14T10:00:00Z"},
 "chunk_count":6,"created_at":"...","updated_at":"..."}
```

Errors: `409 {"detail":{"message":"This file is already indexed","document_id":"uuid"}}`;
`422 {"detail":{"message":"Possible secret detected (...)","document_id":"uuid"|null}}`;
`413`-equivalent size rejection is returned as `422` with the limit in the message.

### GET /documents?q=&status_filter=&limit=

Array of `Document`, newest first, soft-deleted excluded.

### GET /documents/{id}

`Document` or `404`.

### GET /documents/{id}/chunks?limit=

Array of `{id, ordinal, content, heading_path, page_from, page_to, line_from,
line_to, token_count}` ordered by `ordinal`.

### POST /documents/{id}/reindex

Rebuilds chunks/embeddings from the stored original. `200` `Document`, `422`
when the original is unavailable.

### DELETE /documents/{id}

`204`. Removes chunks, embeddings, graph links and the stored file; tombstones
the row. Audit entry `document.deleted`.

### GET /documents/{id}/export

Download JSON:

```json
{"exported_at":"...",
 "document":{"id":"...","title":"...","original_filename":"...",
   "mime_type":"...","byte_size":640,"page_count":0,"status":"ready",
   "created_at":"...",
   "provenance":{"content_sha256":"...","ingestion":{...},"source_id":null}},
 "chunks":[{"id":"...","ordinal":0,"heading_path":"...","page_from":null,
            "line_from":null,"line_to":null,"token_count":140,"content":"..."}]}
```

### GET /documents/{id}/audit

Last 50 audit entries for the document (`action`, `detail`, `created_at`, `ip`).

## Search

### POST /search

```json
{"query":"reciprocal rank fusion","mode":"hybrid","limit":8,
 "filters":{"document_ids":["uuid"],"mime_types":["application/pdf"],
            "created_after":"2026-01-01T00:00:00Z",
            "created_before":"2026-12-31T00:00:00Z"}}
```

`mode`: `hybrid` (default), `vector`, `keyword`. Response:

```json
{"query":"...","mode":"hybrid","total":3,"took_ms":12,
 "results":[{"chunk_id":"...","document_id":"...","document_title":"design",
   "mime_type":"text/markdown","ordinal":1,"heading_path":"Retrieval > Fusion",
   "page_from":null,"line_from":null,"line_to":null,
   "score":0.032,"vector_score":0.71,"keyword_score":0.0999,
   "snippet":"…reciprocal rank fusion…"}]}
```

Empty query (`""`) returns `422` from validation; no matches returns
`total: 0`.

## Chat

### POST /chat

```json
{"question":"How does Cortex fuse vector and keyword search?",
 "conversation_id":null,"limit":8,
 "filters":{"mime_types":["text/markdown"]}}
```

Response:

```json
{"conversation_id":"uuid","message_id":"uuid","answer":"markdown",
 "mode":"extractive","model":null,
 "citations":[{"marker":1,"chunk_id":"uuid","document_id":"uuid",
   "document_title":"design","heading_path":"Retrieval > Fusion",
   "page":null,"line_from":null,"line_to":null,"snippet":"...","score":0.032}],
 "degraded_reason":null,"latency_ms":38}
```

`mode` is `extractive` without a configured gateway, `llm` with one. With no
retrieved evidence the answer states that and `citations` is empty.
`degraded_reason` explains a provider failure or discarded citations.
`404` for a conversation in another workspace.

### GET /conversations

Up to 50, newest activity first: `{id,title,created_at,updated_at}`.

### GET /conversations/{id}/messages

Ordered `{id, role, content, citations, mode, created_at}`.

### DELETE /conversations/{id}

`204`, cascade removes messages.

## Knowledge graph

- `GET /graph?limit=80&q=&kinds=technology,library&relations=depends_on&origin=confirmed&min_confidence=0.5&include_documents=true`
  → `{nodes:[{id,name,kind,mention_count,degree,origin,confidence,aliases,
  description,document_id}], edges:[{id,source,target,relation,weight,origin,
  confidence,evidence_count}], stats:{node_count,edge_count,by_kind,
  by_relation,confirmed_edges,inferred_edges,truncated,filters}}`.
  Nodes are permission-filtered (space/source grants) and ordered by mentions;
  edges only between returned nodes. `origin` is `all|confirmed|inferred`;
  relation/kind filters are comma-separated; `limit` is clamped to 5–400.
- `GET /graph/search?q=postgres&limit=20&kinds=` → `{nodes:[…]}` name/alias
  search, permission-filtered.
- `GET /graph/stats` → node/edge totals, `by_kind`, `by_relation`, `by_origin`,
  confirmed/inferred counts, documents, topics, average degree, top entities.
- `GET /graph/corrections?limit=20` → `{items:[{id,action,resource_type,
  resource_id,detail,created_at}]}`.
- `GET /graph/entities/{id}` →
  `{…node, degree, relationships:[{id,source,target,relation,weight,origin,
  confidence,evidence_count,direction,other:{id,name,kind,mention_count},
  evidence:[{chunk_id,document_id,document_title,quote,char_start,char_end,
  location,origin,confidence}]}], neighbours:[…], source_document}`; `404` when
  the node is not visible to the caller. Evidence is filtered to accessible
  documents.
- `GET /graph/entities/{id}/expand?limit=40&kinds=` → `{nodes,edges}` connected
  neighbours for incremental rendering.
- `GET /graph/edges/{id}` → edge plus `source_node`, `target_node` and
  `evidence`; `404` when either endpoint or the edge is not visible.
- `PATCH /graph/entities/{id}` `{name?,kind?,description?,aliases?}` → node;
  `409` on a name/kind collision.
- `POST /graph/entities/{id}/merge` `{into_id}` → `{merged_into,source_id}`;
  `409`/`400` on invalid merges. Moves mentions, aliases, edges and evidence.
- `POST /graph/entities/{id}/approve-topic` `{description?}` → approved topic
  node linked to the source node with a manual `related_to` edge.
- `POST /graph/topics` `{name,description?,related_entity_id?}` → `201` topic.
- `DELETE /graph/edges/{id}?reason=` → `204`; records a suppression so
  re-ingestion never recreates the relationship.
- `PATCH /graph/edges/{id}` `{relation?,confidence?,origin?}` → edge; `400` for
  unknown relation/values, `409` when the change would duplicate an edge.

## Memory

- `GET /memory` → active items `{id,content,is_active,created_at}`.
- `POST /memory {"content":"..."}` → `201` item.
- `DELETE /memory/{id}` → `204`.

## Workspace

- `GET /stats` → `{documents,chunks,entities,conversations,sources,storage_bytes,
  last_ingested_at}` for the caller's workspace.
- `GET /sources` → `{id,kind,name,is_approved,config,last_synced_at}[]`.
- `GET /jobs?limit=30` → job records (`kind,status,payload,result,error,...`).
- `GET /audit?limit=50&action=` → audit events, newest first.

## Health

- `GET /healthz` → `{"status":"ok"}`.
- `GET /readyz` → `{"status":"ready"|"degraded",
  "checks":{"database":true,"vector_extension":true}}`.

## Error format

FastAPI default: `{"detail": "message"}` or, for ingestion, a structured object
inside `detail`. `500` returns `{"detail":"Internal server error"}` with details
only in server logs.

## Versioning

The prefix `/api/v1` is stable. Additive fields are non-breaking; removals or
semantic changes require `/api/v2` and a deprecation window (Phase 7, alongside
API keys for Jarvis OS and DevForge AI).
