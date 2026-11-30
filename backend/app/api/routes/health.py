import os
import time

from fastapi import APIRouter, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import text

from app.api.deps import SessionDep
from app.core.config import get_settings
from app.core.heartbeat import read_heartbeat_age
from app.core.metrics import render

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz():
    """Liveness: the process is up and serving. Never touches dependencies."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(session: SessionDep, response: Response):
    """Readiness: every dependency the request path needs is usable."""
    settings = get_settings()
    checks: dict[str, dict] = {}
    ok = True

    started = time.perf_counter()
    try:
        await session.execute(text("SELECT 1"))
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        checks["database"] = {"ok": True, "latency_ms": elapsed}
        checks["vector_extension"] = bool(
            await session.scalar(
                text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname='vector')")
            )
        )
        if not checks["vector_extension"]:
            ok = False
    except Exception as exc:  # noqa: BLE001 - the body reports the failure
        ok = False
        checks["database"] = {"ok": False, "error": type(exc).__name__}
        checks["vector_extension"] = False

    try:
        path = settings.storage_path
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".readyz"
        probe.write_text(str(time.time()))
        probe.unlink()
        checks["storage"] = {"ok": True, "path": str(path)}
    except Exception as exc:  # noqa: BLE001
        ok = False
        checks["storage"] = {"ok": False, "error": type(exc).__name__}

    if settings.redis_url:
        from redis.asyncio import Redis

        client = Redis.from_url(settings.redis_url)
        try:
            await client.ping()
            checks["redis"] = {"ok": True}
        except Exception as exc:  # noqa: BLE001
            ok = False
            checks["redis"] = {"ok": False, "error": type(exc).__name__}
        finally:
            await client.aclose()

    if settings.require_worker:
        heartbeat = await read_heartbeat_age()
        fresh = heartbeat is not None and heartbeat <= settings.worker_heartbeat_seconds * 3
        ok = ok and fresh
        checks["worker"] = {
            "ok": fresh,
            "heartbeat_age_seconds": None if heartbeat is None else round(heartbeat, 1),
        }

    response.status_code = 200 if ok else 503
    return {"status": "ready" if ok else "not_ready", "checks": checks}


@router.get("/metrics")
async def metrics():
    if not get_settings().metrics_enabled:
        return PlainTextResponse("metrics disabled\n", status_code=404)
    return PlainTextResponse(render(), media_type="text/plain; version=0.0.4")


@router.get("/version")
async def version():
    settings = get_settings()
    return {
        "name": settings.app_name,
        "version": "8.0.0",
        "environment": settings.app_env,
        "commit": os.environ.get("GIT_COMMIT", "unknown"),
        "built_at": os.environ.get("BUILD_TIME", "unknown"),
    }
