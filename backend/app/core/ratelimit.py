"""Fixed-window rate limiting and login lockout.

Redis is used when ``REDIS_URL`` is configured, so limits hold across API
instances. Without Redis the counters live in this process, which is correct
for a single instance and documented in docs/SECURITY_HARDENING.md.
"""

import asyncio
import time

from app.core.config import get_settings

_memory: dict[str, tuple[float, int]] = {}
_memory_lock = asyncio.Lock()
_redis_client = None


async def _redis():
    global _redis_client
    settings = get_settings()
    if not settings.redis_url:
        return None
    if _redis_client is None:
        from redis.asyncio import Redis  # imported lazily: optional dependency at runtime

        _redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    return _redis_client


async def _memory_incr(key: str, window_seconds: int) -> tuple[int, int]:
    now = time.monotonic()
    async with _memory_lock:
        started, count = _memory.get(key, (now, 0))
        if now - started >= window_seconds:
            started, count = now, 0
        count += 1
        _memory[key] = (started, count)
        retry_after = max(1, int(window_seconds - (now - started)))
    return count, retry_after


async def increment(key: str, window_seconds: int) -> tuple[int, int]:
    """Return (count in the current window, seconds until the window resets)."""
    client = await _redis()
    if client is None:
        return await _memory_incr(key, window_seconds)
    try:
        count = await client.incr(key)
        if count == 1:
            await client.expire(key, window_seconds)
        ttl = await client.ttl(key)
        return int(count), max(1, int(ttl if ttl and ttl > 0 else window_seconds))
    except Exception:  # noqa: BLE001 - Redis outage must not take auth down
        return await _memory_incr(key, window_seconds)


async def reset(key: str) -> None:
    client = await _redis()
    if client is not None:
        try:
            await client.delete(key)
        except Exception:  # noqa: BLE001 - a stale counter expires on its own
            pass
    async with _memory_lock:
        _memory.pop(key, None)


async def throttle(bucket: str, identifier: str, limit: int, window_seconds: int) -> int:
    """Count a hit and return Retry-After seconds when the limit is exceeded, else 0."""
    key = f"cortex:rl:{bucket}:{identifier}"
    count, retry_after = await increment(key, window_seconds)
    return retry_after if count > limit else 0


async def login_failures(email: str) -> int:
    key = f"cortex:lockout:{email}"
    client = await _redis()
    if client is not None:
        try:
            value = await client.get(key)
            return int(value or 0)
        except Exception:  # noqa: BLE001 - fall back to the local counter
            pass
    count, _ = await _memory_peek(key)
    return count


async def _memory_peek(key: str) -> tuple[int, int]:
    now = time.monotonic()
    settings = get_settings()
    async with _memory_lock:
        started, count = _memory.get(key, (now, 0))
        if now - started >= settings.login_lockout_seconds:
            return 0, 0
        return count, max(1, int(settings.login_lockout_seconds - (now - started)))


async def record_login_failure(email: str) -> int:
    settings = get_settings()
    count, retry_after = await increment(f"cortex:lockout:{email}", settings.login_lockout_seconds)
    return retry_after if count >= settings.login_max_failures else 0


async def clear_login_failures(email: str) -> None:
    await reset(f"cortex:lockout:{email}")


async def close() -> None:
    global _redis_client
    if _redis_client is not None:
        try:
            await _redis_client.aclose()
        finally:
            _redis_client = None


async def ai_budget_retry(identifier: str) -> int:
    """Count one AI request for ``identifier`` and return Retry-After when over budget."""
    settings = get_settings()
    for bucket, limit, window in (
        ("ai-minute", settings.rate_limit_ai_per_minute, 60),
        ("ai-day", settings.ai_daily_request_limit, 86_400),
    ):
        retry_after = await throttle(bucket, identifier, limit, window)
        if retry_after:
            return retry_after
    return 0
