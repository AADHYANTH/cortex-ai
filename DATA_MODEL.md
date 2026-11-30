# Cortex AI — Data Model

PostgreSQL 16+ with the `vector`, `pg_trgm` and `citext` extensions. Source of
truth: `backend/app/models.py`; DDL: `backend/alembic/versions/0001_initial.py`.

## Entity overview

```
users 1─1 workspaces 1─* sources
                 │
                 ├─* documents 1─* chunks ─* entities (via chunk_entities)
                 │                    └─* edges (evidence_chunk_id)
                 ├─* conversations 1─* messages
                 ├─* memory_items
                 ├─* jobs
                 └─* audit_logs
```

Every content row carries `workspace_id`. All queries filter on it; there is no
cross-workspace read path in the API.

## Tables

### users

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| email | citext unique | case-insensitive login |
| password_hash | varchar(255) | `scrypt$n$r$p$salt$hash` |
| display_name | varchar(120) | |
| is_active | bool | disables login without deletion |
| created_at, updated_at | timestamptz | |

### workspaces

One per user in Phase 1 (`owner_id` unique). `settings` jsonb reserved for
retention and privacy preferences.

### sources

An approved origin of content. Phase 1 auto-creates "Direct uploads"
(`kind=upload`). Later: `github`, `folder`, `connector`. `config` holds
non-secret settings; `is_approved` gates ingestion; `last_synced_at` supports
sync diffing.

### documents

| Column | Notes |
| --- | --- |
| content_hash | sha256 of original bytes; unique per workspace. On delete it is re-hashed with a tombstone suffix so re-upload works. |
| storage_path | empty after deletion |
| status | `processing` → `ready` \| `failed`; `deleted` after removal |
| metadata | parser kind, chunk count, embedding model/dim, indexed_at |
| deleted_at | soft delete marker; chunks and file are physically removed |

Unique `(workspace_id, content_hash)` implements dedupe. Index on
`(workspace_id, status)`.

### chunks

| Column | Notes |
| --- | --- |
| document_id | cascade delete |
| ordinal | 0-based position within document, unique per document |
| content | chunk text, the only text retrievable/generatable from |
| token_count | `len(content)//4` estimate |
| heading_path | e.g. `Retrieval > Fusion` |
| page_from/page_to | exact for PDFs |
| line_from/line_to | exact for code |
| embedding | `vector(384)` by default; dimension fixed at migration time |
| tsv | generated `to_tsvector('english', content)`, GIN indexed |

Indexes: GIN on `tsv`, HNSW (`vector_cosine_ops`) on `embedding`.

### entities / chunk_entities / edges / edge_evidence

`entities` are unique per `(workspace_id, normalized_name, kind)` with a
maintained `mention_count`. Kinds are the eleven Phase 4 node types
(`project`, `document`, `technology`, `language`, `library`, `api`, `function`,
`class`, `research_concept`, `named_entity`, `topic`); entities also carry
`aliases`, `description`, `origin` (`extracted`/`manual`), `confidence`,
`is_approved`, `document_id` (for document nodes) and `merged_into_id` (human
merge). `chunk_entities` is the mention link.

`edges` store `src_entity_id → dst_entity_id` with a relation label
(`uses_technology`, `depends_on`, `references`, `implements`, `related_to`,
`derived_from`, `discusses`, `contradicts`), an accumulated `weight`,
`origin` (`confirmed`/`inferred`), `confidence`, `evidence_count`, the latest
`evidence_chunk_id` and `created_by` for manual edges.

`edge_evidence` holds one row per occurrence: `edge_id`, `chunk_id`, the
verbatim `quote`, character offsets, `origin` and `confidence`. Every extracted
edge therefore traces to exact text. `suppressed_edges` records human deletions
so re-ingestion does not recreate them, and `graph_corrections` is the audit
trail of merges, edits, deletions and topic approvals.

Deletion of chunks removes their evidence and entity links; edges without
remaining evidence are removed (manual edges are kept), and entities with no
remaining mentions are removed unless they are documents, topics or manual.

### conversations / messages

Messages store `role`, `content`, `citations` jsonb (validated citation payload
at generation time), `mode` (`llm` or `extractive`), `model`, `latency_ms`.
Citations are persisted as returned to the user, so history is auditable even if
the source is later deleted (the payload keeps a title snapshot and chunk id).

### memory_items

Only user-created entries in Phase 1. No automatic extraction; deletion is
physical. `source_document_id` and `expires_at` prepare Phase 6 scoping.

### jobs

`kind`, `status` (`queued`/`running`/`succeeded`/`failed`), `payload`, `result`,
`error`, timestamps. Phase 1 ingestion writes one job per document; Phase 4
workers will consume the same table.

### audit_logs

Append-only event log: `action` (`auth.login`, `document.ingested`,
`document.rejected`, `document.deleted`, `document.reindexed`,
`chat.answered`, `conversation.deleted`), resource type/id, jsonb detail, IP,
timestamp. Indexed on workspace and time.

## Constraints and integrity

- All foreign keys use `ON DELETE CASCADE` from workspaces, `SET NULL` where the
  evidence may disappear (audit actor, edge evidence, memory source).
- `chunks.ordinal` unique per document prevents duplicate chunk insertion on
  retry.
- `uq_edge` makes co-occurrence accumulation an idempotent upsert.
- Chat and search never read `documents.deleted_at IS NOT NULL` or non-`ready`
  rows.

## Dimension changes

`EMBEDDING_DIM` is read when models are imported and baked into the migration
(384 by default). Switching to a 1536-d hosted model requires a migration that
adds a new column or alters the type and re-embeds all chunks; Phase 2 tooling
will automate this. The API refuses to mix dimensions and surfaces the error.

## Data retention

Deleting a document removes extracted text, embeddings, graph links, the stored
file and the storage reference. Audit entries remain (no content). Export returns
all chunk text plus provenance for portability.
