import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import (
    auth,
    chat,
    client_errors,
    documents,
    evals,
    external,
    github,
    graph,
    health,
    integrations,
    memories,
    memory,
    research,
    search,
    spaces,
    sync,
    workspace,
)
from app.core.config import get_settings
from app.core.logging_config import configure_logging
from app.core.middleware import ObservabilityMiddleware
from app.core.ratelimit import close as close_ratelimit
from app.services import session_tokens, sync_runner, task_runner
from app.services.research import runner as research_runner

settings = get_settings()
configure_logging(settings.log_level, settings.log_json)
logger = logging.getLogger("cortex")

if settings.sentry_dsn:
    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.sentry_environment or settings.app_env,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        send_default_pii=False,
    )
    logger.info("Sentry error tracking enabled")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    sync_runner.set_enqueue_only(settings.worker_external)
    research_runner.set_enqueue_only(settings.worker_external)
    if settings.worker_external:
        logger.info("worker_external=true: API enqueues jobs, scripts/worker.py executes them")
    else:
        try:
            await research_runner.recover_runs()
        except Exception:  # database may not be migrated yet during first boot
            logger.warning("research recovery skipped", exc_info=True)
        try:
            await sync_runner.recover_jobs()
        except Exception:  # database may not be migrated yet during first boot
            logger.warning("sync recovery skipped", exc_info=True)
    try:
        from app.core.db import SessionLocal

        async with SessionLocal() as session:
            purged = await session_tokens.purge_expired(session)
        if purged:
            logger.info("purged expired token revocations", extra={"count": purged})
    except Exception:  # database may not be migrated yet during first boot
        logger.warning("token revocation purge skipped", exc_info=True)
    try:
        yield
    finally:
        await task_runner.drain_tasks()
        await research_runner.drain()
        sync_runner.shutdown()
        await close_ratelimit()


app = FastAPI(
    title="Cortex AI API",
    version="0.1.0",
    description=(
        "Personal knowledge intelligence: ingest approved sources, index them with hybrid "
        "retrieval, and answer with validated citations."
    ),
    docs_url=None if settings.is_production else "/api/docs",
    redoc_url=None,
    openapi_url=None if settings.is_production else "/api/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(ObservabilityMiddleware)


@app.middleware("http")
async def cache_control(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


@app.exception_handler(Exception)
async def unhandled_exception(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


prefix = settings.api_prefix
app.include_router(health.router, prefix=prefix)
app.include_router(client_errors.router, prefix=prefix)
app.include_router(auth.router, prefix=prefix)
app.include_router(documents.router, prefix=prefix)
app.include_router(search.router, prefix=prefix)
app.include_router(chat.router, prefix=prefix)
app.include_router(graph.router, prefix=prefix)
app.include_router(memory.router, prefix=prefix)
app.include_router(workspace.router, prefix=prefix)
app.include_router(spaces.router, prefix=prefix)
app.include_router(evals.router, prefix=prefix)
app.include_router(research.router, prefix=prefix)
app.include_router(memories.router, prefix=prefix)
app.include_router(sync.router, prefix=prefix)
app.include_router(github.router, prefix=prefix)
app.include_router(integrations.router, prefix=prefix)
app.include_router(external.router, prefix="/integration/v1")
