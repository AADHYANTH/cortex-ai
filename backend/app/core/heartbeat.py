"""Worker liveness heartbeat.

The worker writes an epoch timestamp to Redis (when configured) and to a file in
the storage directory. The API's ``/readyz`` reports staleness when
``REQUIRE_WORKER=true``, so a dead worker shows up in health checks instead of
silently dropping jobs.
"""

import time

from app.core.config import get_settings

HEARTBEAT_KEY = "cortex:worker:heartbeat"


def heartbeat_file():
    return get_settings().storage_path / "worker.heartbeat"


async def write_heartbeat(worker_id: str) -> None:
    now = time.time()
    path = heartbeat_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(f"{now}\n{worker_id}\n")
    tmp.replace(path)
    settings = get_settings()
    if settings.redis_url:
        from redis.asyncio import Redis

        client = Redis.from_url(settings.redis_url)
        try:
            await client.set(HEARTBEAT_KEY, f"{now}|{worker_id}", ex=300)
        finally:
            await client.aclose()


async def read_heartbeat_age() -> float | None:
    settings = get_settings()
    if settings.redis_url:
        from redis.asyncio import Redis

        client = Redis.from_url(settings.redis_url)
        try:
            value = await client.get(HEARTBEAT_KEY)
        except Exception:  # noqa: BLE001 - fall back to the file written by this host
            value = None
        finally:
            await client.aclose()
        if value:
            if isinstance(value, bytes):
                value = value.decode("utf-8", "replace")
            try:
                stamp = float(value.split("|", 1)[0])
                return max(0.0, time.time() - stamp)
            except (TypeError, ValueError):
                pass
    path = heartbeat_file()
    try:
        return max(0.0, time.time() - path.stat().st_mtime)
    except OSError:
        return None
