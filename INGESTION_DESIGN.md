# Cortex AI — Ingestion Design

Phase 1 implements synchronous ingestion for uploaded files. The design keeps the
same stages for the Phase 4 worker so moving to a queue does not change parsing,
chunking or indexing behaviour.

## Pipeline

```
screened upload
   │ filename deny-list ─┐
   │ size/empty check    ├─▶ reject (422, audited, nothing stored)
   │ secret content scan ┘
   ▼
dedupe by sha256(workspace, hash) ──▶ 409 with existing document id
   ▼
store original                               (jobs row: running)
   ▼
parse → chunks → embeddings → insert → entities/edges
   ▼
document ready · job succeeded · audit(document.ingested)
```

## Supported inputs (Phase 1)

| Type | Parser | Chunking | Provenance |
| --- | --- | --- | --- |
| `.md`, `.markdown` | UTF-8/UTF-16 decode | heading-aware blocks, 1200 chars, 150 overlap | heading path |
| `.txt`, `.rst`, `.log`, config/data (`.json`, `.yaml`, `.toml`, `.sql`, ...) | decode | heading-aware blocks (headings rarely present) | none |
| `.pdf` | PyMuPDF `get_text("text")` per page | per-page blocks, never crossing pages | exact page number |
| `.docx` | python-docx paragraphs + table rows | heading-aware blocks | none in Phase 1 |
| code (`.py`, `.ts`, `.tsx`, `.go`, `.rs`, ...) | decode | 120-line windows, 15-line overlap | exact line range |

Not supported yet: scanned PDFs (no OCR), images, spreadsheets beyond CSV text,
archives, email. Each is a later phase and currently yields a clear rejection
("No extractable text found").

## Chunking rules

- Target 1200 characters, 150-character overlap (`CHUNK_CHARS`,
  `CHUNK_OVERLAP`). This keeps a chunk well inside typical embedding limits and
  large enough to carry a full argument.
- Markdown headings are tracked with a stack, so every chunk knows
  `Retrieval > Fusion`; the heading path is shown in citations.
- Long blocks are cut at a sentence/space boundary after 60% of the window and
  overlap backwards, so sentences are not split mid-word where avoidable.
- PDF chunks never span pages, so a citation page is always exact.
- Code chunks are line windows so citations can name exact line ranges.
- `token_count` is a `len/4` estimate, used for display and budgeting only.

## Dedupe and idempotency

- `sha256` of raw bytes, unique per workspace. Re-uploading the same file returns
  409 with the existing document id instead of duplicating chunks.
- Deletion hashes the stored hash with a tombstone so the user can upload the
  same file again afterwards without a false duplicate.
- Reindex deletes chunks (and their entity links/edge evidence), then rebuilds
  from the stored original. The document id, title and provenance stay stable.
- Chunk insertion is ordered and unique per `(document, ordinal)`, so a retried
  job cannot silently double-index.

## Secret handling

Filename deny-list and content patterns are listed in `SECURITY_MODEL.md`.
Rejection ordering matters: screening happens **before** the file is written to
disk, so rejected bytes exist only in memory. A `failed` document record and an
audit event preserve the fact of the attempt without the content.

## Jobs

Every ingestion writes a `jobs` row (`kind=ingest_document`, `status`,
`payload`, `result`, `error`, timestamps). In Phase 1 the API request performs
the work; Phase 4 will enqueue by document id and update the same row. Progress
events will be delivered over SSE.

Failure taxonomy:
- validation rejection (filename, size, secret, no text) — 422, no retry;
- parsing error — document `failed`, error class recorded, retry allowed;
- embedding/provider error — document `failed`, provider error class recorded.

## Entity and graph extraction

After chunks are inserted, each chunk is scanned for:

- a curated technology vocabulary (languages, frameworks, databases, concepts)
  with word-boundary matching and longest-term-first ordering;
- function-call identifiers (`snake_case()`), minimum length 4;
- CamelCase multi-word class names.

Mentions upsert `entities` (incrementing `mention_count`) and link via
`chunk_entities`. Every pair of entities in a chunk upserts a `co_occurs` edge,
incrementing `weight` and recording the newest `evidence_chunk_id`. This is
deliberately deterministic and traceable; LLM-based relation extraction (e.g.
"uses", "depends_on") is Phase 6.

## Reindex and deletion semantics

| Action | Effect |
| --- | --- |
| Reindex | chunks/links/edges rebuilt from stored original; embeddings regenerated; audit written |
| Delete | chunks, entity links, edge evidence, stored file removed; document tombstoned; audit written |
| Export | JSON with document metadata, sha256 provenance, ingestion metadata and every chunk |

## Limits and next steps

- Synchronous work blocks a request; a 200-page PDF takes seconds to tens of
  seconds depending on the embedder.
- No OCR, spreadsheets, archives or remote sources yet.
- No incremental re-parse on file edit; re-upload + dedupe is the Phase 1 path.
- Phase 4 adds queueing, retries, progress streaming and cancellation; Phase 5
  adds Tree-sitter structural chunks and GitHub sync with change detection.
