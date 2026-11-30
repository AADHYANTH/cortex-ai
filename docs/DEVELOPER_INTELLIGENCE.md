# Developer Intelligence — Architecture

Phase 7 turns Cortex into a hub other products build on: repositories flow in, intelligence flows out through a contract-stable external API.

```
GitHub ──(GithubClient: REST, retries)──► GithubConnection (encrypted PAT)
                                            │
                              discover ▼    │ approve/revoke
                                        GithubRepo
                                            │ index task (idempotent)
                        SyncSource(git) ──► Phase 6 pipeline (clone→chunk→embed)
                                            │
                                    CodeSymbol index (repo, path, line_start..line_end)
                                            │
        ┌───────────────────────────────────┴───────────────────────────┐
        ▼                                                               ▼
 Dashboard (github page, symbols search)              External API /integration/v1
                                                      (service tokens, rate limits, logs)
        │                                                               │
        └────────────► IntegrationTask engine ◄──── webhooks (HMAC) ────┘
```

## Components

- **`services/github.py`** — thin REST client; injectable transport for tests; typed errors with categories the request log aggregates.
- **`services/repo_index.py`** — pure symbol extraction (`extract_symbols(path, content)`, no I/O) + `index_repo` orchestration (sync job → status updates → symbol rebuild in one transaction per pass).
- **`services/integration_gateway.py`** — token issuance/hashing (SHA-256, raw token never stored), scope table, sliding-window rate limiter, `TokenContext` that carries request/trace ids and finishes into an `IntegrationRequestLog`.
- **`services/integration_tasks.py`** — idempotency (unique `(workspace_id, idempotency_key)`), lifecycle state machine, cancellation flag, webhook signing (HMAC over `"{ts}." + body`), SSRF-guarded delivery with retries.
- **`services/task_runner.py`** — in-process asyncio workers for queued tasks (swap for a queue worker without changing the contract).
- **`api/routes/external.py`** — the only surface service tokens can reach; every handler wraps `authenticate_token → require_scope → work → log_request` in a `finally`.

## Design decisions

- **Reuse, not reimplementation**: repo indexing rides the Phase 6 sync pipeline, so dedup, permissions and embeddings behave identically for uploads and repos.
- **Idempotency at the API boundary**: clients can retry safely; the engine is the dedupe point, not the client.
- **Scopes as strings, checked per handler**: no global middleware magic; a handler declares exactly what it needs and that scope is what the log shows.
- **Symbols are derived data**: rebuilding deletes and re-extracts per repo+branch; correctness over incrementality (indexing is already incremental at the file level via content hashes).
- **Contracts over convenience**: the external API version lives in the path (`/integration/v1`) and its error/log shape is part of the contract (see `API_CONTRACTS.md` and `docs/EXTERNAL_API_GUIDE.md`).
