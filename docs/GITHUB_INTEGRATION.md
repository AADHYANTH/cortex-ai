# GitHub Integration — Setup and Security

## Connecting

1. Dashboard → **GitHub** (Phase 7 nav item).
2. Create a fine-grained personal access token on GitHub with **Contents: read** (and *Metadata: read*, implicit). GitHub App installations are supported via `kind: "app"` + installation id.
3. Paste it with a connection name. Cortex validates the token, discovers your repositories and stores the credential **encrypted (Fernet/AES, key derived from the server secret)**. Only a SHA-256 fingerprint prefix is ever displayed again — the token cannot be retrieved from the dashboard.

## Approving and indexing

- Nothing is indexed until you **Approve** a repository (per repo + branch). Revoke stops future index runs; already-ingested documents remain until deleted via Sources.
- **Index** queues an async task that shallow-clones over https (token embedded only in the clone URL, never logged), runs the standard ingestion pipeline (validation, dedup, chunking, embeddings) and then rebuilds the code-symbol index.
- Index status: `never → queued → running → indexed | error`, with per-run stats (added/changed/unchanged/deleted, symbol count, head commit).

## Code symbols

Symbols are extracted from indexed source files with **real line ranges**:

| Language | Method | Extracts |
|---|---|---|
| Python | `ast` | functions, classes, methods, imports (accurate end lines, signatures via `ast.unparse`) |
| JS / TS / JSX / TSX | regex | classes, functions, imports |
| Java | regex | classes, methods |
| Go | regex | functions (incl. receiver funcs), imports |

Query them with `GET /api/v1/github/symbols?q=<name>&repo=<full_name>&kind=<function|class>`. Each hit includes `path`, `line_start`, `line_end`, `signature`, `language` so agents can jump straight to the code.

## Security model

- Least privilege: indexing only needs read access; approve/revoke is explicit per repo.
- Secrets: encrypted at rest, never returned by any API, fingerprinted for verification; delete replaces the row status with `revoked`.
- Network: clone URLs must be https; the GitHub client enforces timeouts and retries, and surfaces rate-limit exhaustion as `429`-category `github_rate_limited` instead of crashing.
- SSRF: webhook URLs from integrations must be https + public addresses (see External API guide); the same guard philosophy applies to clone targets.
- Audit: connection changes and index runs are recorded with actor, workspace and status detail.
