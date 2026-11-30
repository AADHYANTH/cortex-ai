# External Integration API — Guide for Jarvis OS, DevForge AI and other services

Base URL: `/integration/v1` (external, token-authenticated). Dashboard APIs live under `/api/v1` with session auth and are not documented here.

## Authentication

1. In the dashboard: **Settings → Integrations → Create token** (or `POST /api/v1/integrations/tokens`).
2. Pick scopes. Available: `search:read`, `ask:read`, `memory:read`, `memory:write`, `research:read`, `research:write`, `code:read`, `tasks:read`, `tasks:write`, `webhooks:write`.
3. Optionally narrow the token to specific space ids; optionally set a per-minute rate limit (default 60) and TTL (default 30 days).
4. The raw token `ctx_<client>_<secret>` is shown **once**. Store it in your secret manager.

Send it as `Authorization: Bearer ctx_...`. Requests also accept `X-Request-Id` and `X-Trace-Id` headers; otherwise the server generates them and returns the request id.

## Endpoints

| Method | Path | Scope | Notes |
|---|---|---|---|
| GET | `/integration/v1/health` | `search:read` | Liveness + client identity |
| POST | `/integration/v1/ask` | `ask:read` | Grounded answer + citations |
| POST | `/integration/v1/research/tasks` | `research:write` | Async research; 202 + task id |
| GET | `/integration/v1/tasks/{id}` | `tasks:read` | Status, progress, result |
| GET | `/integration/v1/tasks` | `tasks:read` | List (filter by `status`) |
| POST | `/integration/v1/tasks/{id}/cancel` | `tasks:write` | Cancel queued/running task |

### Ask

```json
POST /integration/v1/ask
{ "question": "How does ingestion dedupe?", "space_ids": [], "limit": 8, "mode": "grounded" }
```

Response: `answer`, `citations[]`, `mode`, `insufficient`, `note`, `timings`, `request_id`.
`mode`: `grounded` (strict citations) | `balanced` | `broad`. When the corpus cannot support an answer, `insufficient` is true — surface that rather than the text.

### Research tasks

```json
POST /integration/v1/research/tasks
{ "question": "Survey our auth design", "depth": "deep",
  "idempotency_key": "ticket-4821", "webhook_url": "https://your.service/hooks/cortex" }
```

- Retrying with the same `idempotency_key` returns the original task (`reused: true`) — safe to retry on timeout.
- `webhook_url` must be **https on a public host** (localhost, private IPs and non-https are rejected).

### Webhooks

Delivery is `POST` JSON `{event, task_id, kind, status, progress, result, error}` with headers:

- `X-Cortex-Timestamp` — unix seconds
- `X-Cortex-Signature` — `sha256=<hmac_sha256(secret, "<ts>.<body>")>`

Verify within 300 s of the timestamp (replay protection). Up to 3 attempts with exponential backoff; final delivery status is on the task record.

## Errors

Structured JSON `{"detail": "..."}` with meaningful status codes: `401` missing/invalid/revoked/expired token, `403` scope denied, `404` unknown resource, `422` validation, `429` rate limit (headers include remaining window server-side). Every response carries an `X-Request-Id` — quote it when contacting support; request-level logs with duration and retrieval metrics are queryable in the dashboard (`GET /api/v1/integrations/logs`).

## Rate limits

Per token, sliding 60 s window, default 60 req/min (max 600). On 429, back off and retry after the window resets; the request was **not** logged as processed.

## SDKs

Python:

```python
from cortex_sdk import CortexClient
client = CortexClient(base_url="https://cortex.example.com", token="ctx_jarvis_...")
answer = client.ask("How does ingestion dedupe?")
task = client.create_research_task("Survey auth design", idempotency_key="t-1", webhook_url="https://…")
done = client.wait_for_task(task["task_id"])
```

TypeScript:

```ts
import { CortexClient } from "@/lib/cortex-client";
const cortex = new CortexClient({ baseUrl: "https://cortex.example.com", token });
const task = await cortex.createResearchTask("Survey auth design", { idempotencyKey: "t-1" });
const done = await cortex.waitForTask(task.task_id);
```
