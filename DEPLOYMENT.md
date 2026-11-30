# Deployment

## Docker Compose stack

`docker-compose.yml` defines five services:

| Service | Image | Port | Health check | Notes |
|---|---|---|---|---|
| `db` | `pgvector/pgvector:pg16` | none published | `pg_isready` | named volume `pgdata`, not exposed |
| `redis` | `redis:7-alpine` | none published | `redis-cli ping` | named volume, not exposed |
| `api` | built from `backend/Dockerfile` | none published | `GET /api/v1/healthz` | non-root, read-only root |
| `worker` | same image, worker command | none | heartbeat file | depends on `api` being started |
| `web` | built from `Dockerfile` | `${WEB_PORT:-3000}:3000` | HTTP probe | read-only root, only public port |

`db` and `redis` publish no host ports. Only `web` is reachable from outside.

## First deployment

```bash
cp .env.example .env
# set SECRET_KEY, POSTGRES_PASSWORD, and APP_ENV=production
docker compose config -q          # validate the manifest
docker compose build              # build api/worker/web images
docker compose up -d
docker compose ps                 # every service should be healthy
```

The API container runs `alembic upgrade head` before starting the server. The
worker starts as soon as the API container exists, deliberately not waiting for
API health — a mutual dependency would deadlock both.

## Environment

- `.env` is mounted into `api`/`worker`; never commit it.
- `APP_ENV=production` enforces a strong `SECRET_KEY`.
- `HSTS_ENABLED=true` adds `Strict-Transport-Security` (only behind TLS).
- `WORKER_EXTERNAL=true` (the Compose default) makes readiness require a live
  worker heartbeat.

## Operations

```bash
docker compose logs -f api worker      # structured JSON logs
docker compose restart worker          # safe: jobs are recovered from the DB
docker compose down                    # keeps named volumes
docker compose down -v                 # removes data — destructive
```

Graceful shutdown: `docker compose stop api` sends SIGTERM; uvicorn finishes
in-flight requests, the lifespan drains background tasks, then the process
exits via the re-raised signal (exit code 143 in Docker, which is expected).

## Scaling

- API is stateless; run several replicas behind a proxy. Rate limits and
  heartbeats move to Redis when `REDIS_URL` is set.
- One worker per deployment is sufficient; job claiming uses `FOR UPDATE SKIP
  LOCKED`, so multiple workers are safe but unnecessary for a single user.

## Verified state

`backend/scripts/verify_deployment_phase8.py` checks the manifest, builds all
images, verifies readiness (database, pgvector, worker heartbeat) and graceful
shutdown, and runs a production web build. Container *startup* is environment
dependent: hosts whose cgroup v2 hierarchy is threaded refuse to create
container tasks. See `audit/DEPLOYMENT_VERIFICATION.md` for the result on the
reference host.
