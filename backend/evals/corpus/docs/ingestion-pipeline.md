# Ingestion Pipeline

Documents are parsed, validated, chunked, embedded and indexed in one
transactional pass.

## Chunking

Markdown and text are split on heading and paragraph structure into chunks of
at most **1200 characters**, with an overlap of **150 characters** between
consecutive chunks so a sentence split across a boundary remains retrievable.
Code files are chunked by lines: 120 lines per chunk with 15 lines of overlap.

## Deduplication

Every upload is hashed with SHA-256. If the hash matches an existing document
in the workspace, the upload is rejected as a duplicate with HTTP 409 instead
of creating a second copy.

## Validation

Filenames are checked against a blocklist (archives, executables, key files).
Text content is scanned for secret patterns such as private keys, cloud access
keys and tokens. A match rejects the upload and records the reason on the job.
The same scan runs on PDF and DOCX text after extraction.

## Embeddings

Chunks are embedded in batches of **32** with the workspace's embedding model.
The model id and dimension are recorded on the document, so retrieval can tell
when the corpus was indexed with a different model. Changing the embedding
dimension requires a migration and a full re-index; the API rejects dimension
changes rather than writing unusable vectors.

## Job tracking

Each upload creates a job row that moves through queued, processing, ready or
failed. Failures store the reason on both the job and the document, and the
document is excluded from retrieval until it is re-indexed successfully.
