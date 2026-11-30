# End-to-End Results — Phase 8

Command: `cd backend && python3 scripts/e2e_phase8.py`
Last run: **46 of 46 checks passed**, exit code 0, 2026-11-27 (UTC).
The script creates its own database, serves the API on a private port and talks
to it over HTTP with real tokens, exactly as an external client would.

| Scenario | Area | Result |
|---|---|---|
| A — Document intelligence | Upload Markdown/PDF/code, dedup, extraction, hybrid search with a citation and highlight | PASS |
| B — Code intelligence | GitHub connection, repo approval, indexing, Python symbols with line ranges | PASS |
| C — Research intelligence | Project, run to completion, evidence, report with citations, export | PASS |
| D — Knowledge graph | Node and edge counts, evidence-backed edges, entity search | PASS |
| E — Memory | Create, semantic search, conflict handling, version history | PASS |
| F — Synchronization | Folder source, first sync, incremental change detection | PASS |
| G — Security | Cross-workspace access denied (404), scope outside a service token denied (403), restricted source protection, unauthenticated requests rejected | PASS |
| H — Recovery | Job recovery after interruption, retry of a failed parse | PASS |
| I — Integration | External API with idempotency key, task polling, webhook delivery, memory and code context scopes | PASS |
| J — Deployment | See `audit/DEPLOYMENT_VERIFICATION.md` — 9/9 checks PASS; container start BLOCKED on this host | PASS / BLOCKED |

## UI checks (Playwright, production build)

| Width | Flow | Result |
|---|---|---|
| 390 × 844 | `/login` → dashboard → `/search` (filters visible) | Pass. Interactive, 0 page errors, 0 console errors, 0 failed requests, no overflow, 0 clipped, 0 overlap, 0 low-contrast. |
| 1280 × 900 | same flow | Pass. Interactive, 0 page errors, 0 console errors, no overflow, 0 clipped, 0 overlap, 0 low-contrast; one aborted RSC prefetch, normal on navigation. |

Both runs went through the public preview host the user actually opens.

## Note on the dev server

During this pass the dev server transiently served a stale webpack chunk
(`__webpack_require__.n is not a function`) after `.next` had been rebuilt
underneath it. Stopping the dev server, removing `.next` and rebuilding cleared
it; the shipped configuration is the production build, which passed both
viewport checks above.
